# 0023: A lab PC goes on the school's network only under its registered name and address

- Status: Proposed
- Date: 2026-12-24

## Context

- The school's network lets devices in by hardware (MAC) address, and its owner keeps a list of the PCs' addresses and
  names. A PC must match its entry.
- Installing Windows gives a PC a temporary name and then a new one. The USB stick (ADRs 0019, 0020) used to put the
  Wi-Fi on by itself, before anyone had entered the new name.
- We don't run that network, so we can only make sure our PCs match the list.

## Decision

- **The Wi-Fi stays off after the install.** A desktop shortcut, "MLab - Connect", turns it on once this PC's name and
  Wi-Fi address match the approved list: `pcs.csv`, on the stick or, newer, in `MLab-PCs` on any USB drive. If they
  don't match, it says why and stays off. Without an address in a list, someone has to type the PC's name to confirm.
- **Each PC saves its line** (serial number, name, addresses) on every USB drive that's in, at the end of the install and
  at each "MLab - Connect". `make-usb.sh --collect` makes one list of them, for the network's owner, and refuses one in
  which a name or an address is there twice. One stick is enough: any other drive can collect.
- **Random hardware addresses are off** in the stick's Wi-Fi settings, as in the agent's.
- **Adapters on USB are left out:** their address moves with them from PC to PC.
- **`MLAB_USB_SET_MAC`** (off by default) gives each PC the address in `pcs.csv` instead of its own. It's for when the
  network's owner wants made-up addresses in the list, and only with their agreement: it isn't a way around the list.
  The addresses must be of the made-up kind (second digit 2, 6, A or E), which is all Windows' Wi-Fi drivers take.

- **Windows' recovery environment is off on lab PCs** (`MLAB_PCS_RECOVERY_OFF`, on by default; agent 0.13.1). Shift +
  Restart on the sign-in screen needs no password, and "Reset this PC" there would bring the PC back without its name, the
  domain or the agent. The agent looks once an hour, because Windows' large updates may turn it on again. Teacher PCs
  keep it; a PC that becomes one, or loses the agent, gets it back.

## Consequences

- One more step on each PC, and nobody has to be fast: a PC that isn't registered yet stays off the network.
- "MLab - Connect" can't stop someone with the administrator's password from joining the Wi-Fi by hand.
- **A made-up address lives in Windows only.** Installing Windows again, a reset, another system started from USB or
  sometimes a new driver brings the PC's own address back. So with `MLAB_USB_SET_MAC` the PCs' own addresses should come off
  the list, and the names must stay as they are.
- Students can't change either: both need an administrator.
- **Starting a PC from USB is still open.** The Shift + Restart menu itself stays, without the reset and the repair tools:
  it still offers a USB start, the firmware's settings and safe mode. A firmware (BIOS) password with USB start turned
  off closes the first two, by hand on each PC.
- A lab PC that doesn't start can't repair itself: it gets the USB stick again. Nothing on it is lost, since profiles
  are wiped anyway and files are on the server.

## Tested

- In a Windows 11 VM with no network: a full install without anyone at it (name from the list, both shortcuts, its line on a USB
  drive); changing an adapter's address and back; every outcome of "MLab - Connect", with a stand-in for the Wi-Fi adapter.
- On a joined Windows 11 VM: the agent updated itself, turned the recovery environment off, and Shift + Restart no longer offered
  the reset.
- **Not yet:** a real Wi-Fi adapter, neither connecting nor taking a made-up address.
