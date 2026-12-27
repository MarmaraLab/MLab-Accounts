# 0031: The USB stick gives out the PCs' names and addresses

- Status: Proposed
- Date: 2026-12-27
- Adds to ADR 0020 (names) and ADR 0023 (addresses). Both stay as they are for PCs listed by serial number.

## Context

- A PC's name, and with `MLAB_USB_SET_MAC` its Wi-Fi address, came from a list by serial number. Somebody had to collect about
  30 serial numbers before the first install.
- With made-up addresses nothing on the list depends on which PC gets which line. The network's owner can enter all of them
  before any PC is touched.

## Options

- **A serial number list only**, as before. Exact, but slow to make and easy to mistype.
- **A counter on the stick.** Simple, but a PC that's installed again, or whose install failed, gets a second name and address.
- **Names on the stick, and a record of which PC has which.** Chosen.

## Decision

- **A `*` in place of the serial number in `pcs.csv`** means: for the next PC. Both kinds of line can be in one list.
  `make-usb.sh --pairs pcs.csv LAB1-PC 1-10` makes such a list with random addresses of the made-up kind.
- **Before Setup starts, the stick looks the PC up by its serial number.** A PC it knows keeps its name. A new one gets the first
  name nobody has, and the stick writes that down. The screen shows the name, for a label on the PC.
- **A PC the stick hasn't seen always waits for someone to press OK**, also when the disk is erased without the disk page. Cancel
  uses up no name.
- **The record is the kit's own `pcs.txt` on the stick.** Setup copies it to the PC, and the rest works as with a list by serial number.
- **One list, one stick.** Sticks don't know what others gave out, and a name or address used twice is what the list is there to
  prevent. So `make-usb.sh --write` refuses to put an image with names on a second stick.
- **If anything goes wrong** (no names left, a PC without a usable serial number, a stick that can't be written), the PC gets
  no name from the stick, nothing is erased by itself, and Windows asks for a name at the end.

## Consequences

- No serial numbers to collect. Names follow the order of the installs, so go along the desks in order.
- **Install a PC again with the same stick,** or it gets another name. For a PC whose name matters, or if its stick is lost, use
  a line with its serial number.
- A lost stick takes its record along. The PCs keep their names, and the server has those that joined. Don't use its list again.
- Writing the image to the same stick again erases the record too.

## Tested

- The start script against made-up PCs: 24 cases, among them a read-only stick, no names left, and makers' placeholder serial numbers.
- In VMs, with the Turkish ISO: a whole install with the disk erased by the stick, which ended with the name it had shown. With
  the disk page: the second PC got the second name, and the first kept its own after its power was cut.
- **Not yet:** a real stick and laptop, and a real Wi-Fi adapter taking its address (ADR 0023).
