// Decides whether this PC's disk may be erased without Setup's disk page (ADR 0020). If so, it
// partitions the disk and leaves answers.xml, the answer file with that disk in it, for start.cmd.
// If not, or if anything is unexpected, it leaves nothing: Setup then asks for the disk.
// Exit code 10: turn the PC off.
// It also gives the PC its name, if the stick has names to give out (ADR 0031).
// make-usb.sh turns this file into UTF-16, so cscript reads the Turkish letters in any Windows.
var fso = new ActiveXObject('Scripting.FileSystemObject');
var shell = new ActiveXObject('WScript.Shell');
var wmi = GetObject('winmgmts:\\\\.\\root\\cimv2');
var HERE = fso.GetParentFolderName(WScript.ScriptFullName) + '\\';
var STICK = 'MLAB-USB', SECONDS = 60;
var OK_CANCEL = 1, WARNING = 48, SECOND_BUTTON = 256, ON_TOP = 4096;

function query(text) {
  var found = [];
  for (var e = new Enumerator(wmi.ExecQuery(text)); !e.atEnd(); e.moveNext()) found.push(e.item());
  return found;
}
function trim(text) { return String(text === null ? '' : text).replace(/^\s+|\s+$/g, ''); }
function plain(text) { return trim(text).toUpperCase().replace(/[^A-Z0-9]/g, ''); }
function read(path) {
  var file = fso.OpenTextFile(path, 1), text = file.AtEndOfStream ? '' : file.ReadAll();
  file.Close();
  return text;
}
function write(path, text) { var file = fso.CreateTextFile(path, true); file.Write(text); file.Close(); }
function gb(disk) { return Math.round(Number(disk.Size) / 1e9) + ' GB'; }

function diskpart(lines) {
  write(HERE + 'diskpart.txt', lines.join('\r\n') + '\r\n');
  return shell.Run('%COMSPEC% /c diskpart /s ' + HERE + 'diskpart.txt > ' + HERE + 'diskpart.log', 0, true) === 0;
}

// Runs once the disk page can't be skipped, saying why.
function askInstead(why) {
  WScript.Echo(why);
  WScript.Echo('Kurulum, hangi diske kurulacağını soracak.');
  WScript.Sleep(5000);
  WScript.Quit(0);
}

// The stick: its disk's number and its drive letter, or null. A USB disk can take a few seconds to appear.
function findStick() {
  for (var i = 0; i < 20; i++) {
    var volumes = query("SELECT * FROM Win32_LogicalDisk WHERE VolumeName='" + STICK + "'");
    if (volumes.length === 1) {
      var parts = query("ASSOCIATORS OF {Win32_LogicalDisk.DeviceID='" + volumes[0].DeviceID +
        "'} WHERE AssocClass=Win32_LogicalDiskToPartition");
      if (parts.length === 1) return { disk: parts[0].DiskIndex, letter: volumes[0].DeviceID };
    }
    WScript.Sleep(1000);
  }
  return null;
}

// The one disk that isn't the stick, or null. Anything else plugged in, and Setup asks.
function onlyDisk(stick) {
  var disks = query('SELECT * FROM Win32_DiskDrive'), others = [];
  for (var i = 0; i < disks.length; i++) {
    // A card reader without a card has no size.
    if (disks[i].Index !== stick && Number(disks[i].Size) > 0) others.push(disks[i]);
  }
  if (others.length !== 1 || /^USB/i.test(trim(others[0].InterfaceType)) || /^USB/i.test(trim(others[0].PNPDeviceID))) return null;
  return others[0];
}

// This stick leaves a file on the disk's first partition (the EFI one, which BitLocker never locks).
function alreadyInstalled(disk) {
  var letter = 'S';
  if (!diskpart(['select disk ' + disk, 'select partition 1', 'assign letter=' + letter])) return false;
  var found = fso.FileExists(letter + ':\\mlab-usb.txt');
  diskpart(['select disk ' + disk, 'select partition 1', 'remove letter=' + letter]);
  return found;
}

// Names (ADR 0031) -------------------------------------------------------------------------------
// The kit's pcs.txt says which PC has which name: "SERIAL NAME [ADDRESS]". It's both the list the stick came with
// and the record of what it has given out since. Setup copies it to the PC, which finds itself in it by its serial
// number (first-logon.ps1). mlab-names.txt has the names to give out: "NAME [ADDRESS]".

function table(path) {
  var rows = [], lines = fso.FileExists(path) ? read(path).split(/\r?\n/) : [];
  for (var i = 0; i < lines.length; i++) if (trim(lines[i])) rows.push(trim(lines[i]).split(' '));
  return rows;
}
function record(stick) { return stick.letter + '\\sources\\$OEM$\\$1\\MLab\\pcs.txt'; }
function names(stick) { return stick.letter + '\\mlab-names.txt'; }

// Some makers leave the same words there on every PC.
function usable(serial) {
  return serial.length >= 6 && !/^(.)\1*$/.test(serial) && !/OEM|DEFAULT|SERIALNUMBER|NOTSPECIFIED|NOTAPPLICABLE|INVALID|0123456789/.test(serial);
}

// This PC's name: the one it has, or the first nobody has. null: none, and it's asked for later.
function pick(stick, serial) {
  if (!usable(serial)) return null;
  var given = table(record(stick)), free = table(names(stick)), taken = {}, i;
  for (i = 0; i < given.length; i++) {
    if (given[i][0] === serial) return { name: given[i][1], known: true };
    taken[given[i][1]] = true;
  }
  for (i = 0; i < free.length; i++) if (!taken[free[i][0]]) return { name: free[i][0], line: serial + ' ' + free[i].join(' ') };
  return null;
}

// Writes down that the name is this PC's, before anything else happens.
function take(stick, serial, pc) {
  if (!pc || pc.known) return;
  var file = fso.OpenTextFile(record(stick), 8, true);
  file.Write('\r\n' + pc.line + '\r\n');
  file.Close();
  var now = pick(stick, serial);
  if (!now || !now.known || now.name !== pc.name) throw new Error('ad USB belleğe yazılamadı');
}

// Setup asks for the disk; here only the name is shown and written down.
function nameOnly(stick, serial, pc) {
  if (!pc) {
    if (stick && fso.FileExists(names(stick)))
      WScript.Echo(usable(serial) ? 'Bu USB bellekte ad kalmadı.' : 'Bu bilgisayarın seri numarası yok, ad verilemiyor.');
    return;
  }
  var answer = shell.Popup('Ad:  ' + pc.name + '\nSeri no:  ' + serial + '\n\n' +
    (pc.known ? SECONDS + ' saniye sonra kendiliğinden devam eder.\n' : 'Bu ad şimdi bu bilgisayara verilecek: bilgisayarı bu adla etiketleyin.\n') +
    'Tamam (OK):  devam.\nİptal (Cancel):  bilgisayarı kapat.', pc.known ? SECONDS : 0, 'MLab', OK_CANCEL + ON_TOP);
  if (answer === 2) WScript.Quit(10);
  take(stick, serial, pc);
}

function main() {
  var product = query('SELECT * FROM Win32_ComputerSystemProduct')[0];
  var system = query('SELECT * FROM Win32_ComputerSystem')[0];
  var serial = plain(query('SELECT * FROM Win32_BIOS')[0].SerialNumber);
  var stick = findStick(), pc = stick && pick(stick, serial);
  // Setup asks for the disk after all.
  function leave(why) { nameOnly(stick, serial, pc); if (why) askInstead(why); WScript.Quit(0); }
  if (!stick) askInstead('USB bellek diğer disklerden ayırt edilemedi.');
  if (!fso.FileExists(HERE + 'model.txt')) leave('');

  var wanted = trim(read(HERE + 'model.txt')).toUpperCase();
  var models = [trim(product.Version), trim(system.SystemFamily), trim(system.Model)], model = '';
  for (var i = 0; i < models.length; i++) if (models[i].toUpperCase() === wanted) model = models[i];
  if (!model) leave('Bu bilgisayar "' + models.join('" / "') + '": USB belleğin kendiliğinden sildiği model değil.');
  var disk = onlyDisk(stick.disk);
  if (!disk) leave('Bu bilgisayarda tek bir dahili disk yok ya da başka bir aygıt takılı.');

  var hasList = fso.FileExists(record(stick)) || fso.FileExists(names(stick));
  var about = 'Bilgisayar:  ' + model + ', seri no ' + (serial || 'bilinmiyor') +
    '\nAd:  ' + (pc ? pc.name : hasList ? 'LİSTEDE YOK' : 'sonra sorulacak') +
    '\nDisk:  ' + trim(disk.Model) + ', ' + gb(disk) + '\n\n';

  // Also what stops a PC that starts from the stick again, halfway through, from being erased in a loop.
  if (alreadyInstalled(disk.Index)) {
    var again = shell.Popup(about + 'Bu bilgisayara bu USB bellekten Windows zaten kuruldu.\n\n' +
      'Kalsın: USB belleği çıkarın, sonra İptal (Cancel) deyin. Bilgisayar kapanır.\n' +
      'SİLİP yeniden kurmak için: Tamam (OK) deyin.', 0, 'MLab', OK_CANCEL + WARNING + SECOND_BUTTON + ON_TOP);
    if (again !== 1) WScript.Quit(10);
  } else {
    // With a list, only the PCs already on it start by themselves.
    var known = pc && pc.known, wait = hasList && !known ? 0 : SECONDS;
    var answer = shell.Popup(about + 'BU DİSKTEKİ HER ŞEY SİLİNECEK ve Windows kurulacak.\n\n' +
      (wait ? wait + ' saniye sonra kendiliğinden başlar.\n' :
        pc ? 'USB bellek bu bilgisayarı ilk kez görüyor, sizi bekliyor.\n' : 'Bu bilgisayar listede olmadığı için sizi bekliyor.\n') +
      'Tamam (OK):  şimdi sil ve kur.\nİptal (Cancel):  silme, diski ben seçeyim.',
      wait, 'MLab', OK_CANCEL + WARNING + SECOND_BUTTON + ON_TOP);
    if (answer !== 1 && !(wait && answer === -1)) leave('Hiçbir şey silinmedi.');
  }
  take(stick, serial, pc); // before erasing: if the stick can't be written, nothing is erased

  WScript.Echo('Disk ' + disk.Index + ' siliniyor (' + trim(disk.Model) + ')...');
  // Microsoft's own layout for UEFI PCs, the recovery partition last.
  if (!diskpart(['select disk ' + disk.Index, 'clean', 'convert gpt',
      'create partition efi size=300', 'format quick fs=fat32 label=System', 'assign letter=S',
      'create partition msr size=16',
      'create partition primary', 'shrink minimum=1024', 'format quick fs=ntfs label=Windows',
      'create partition primary', 'format quick fs=ntfs label=Recovery',
      'set id=de94bba4-06d1-4d40-a16a-bfd50179d6ac', 'gpt attributes=0x8000000000000001'])) {
    WScript.Echo(read(HERE + 'diskpart.log'));
    askInstead('Disk hazırlanamadı.');
  }
  write('S:\\mlab-usb.txt', 'Windows was installed here from the MLab USB stick (ADR 0020).\r\n');
  diskpart(['select disk ' + disk.Index, 'select partition 1', 'remove letter=S']);
  write(HERE + 'answers.xml', read(HERE + 'answers-disk.xml').replace('@DISK@', String(disk.Index)));
}

try { main(); } catch (e) {
  if (fso.FileExists(HERE + 'answers.xml')) fso.DeleteFile(HERE + 'answers.xml');
  askInstead('Hata: ' + e.message);
}
