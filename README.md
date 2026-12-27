# MLab Accounts

English | [Türkçe](README.tr.md)

School accounts and computer lab management that a school runs on its own server. Each student gets
one account, made from the school's student list. It signs them in to the lab PCs, opens their files
and works on the school's web apps. Teachers and admins run the lab from one dashboard.

The interface is in Turkish. All the names and accounts in the pictures are made up.

![The screens of the PCs in a room](docs/images/screens.png)

> **Status:** built, and tested with a Windows 11 laptop and virtual machines. Not used in a school yet.

## What it does

### Accounts

- **Made from the school's list.** Upload an `.xlsx`, `.xls` or `.csv`, see what would change, then apply
  it. New students, class changes, leavers and returning students are all handled.
- **The school number is the username** (`611`). When the school gives a number to someone else, the old account
  and its files are deleted first, so nothing passes from one student to the next.
- **A clean start each year.** Empty the students' folders except for those you pick, by hand or from a spreadsheet.
  Leavers are deleted after a waiting period you set, or at once.
- **Password slips** to print and hand out. Students choose their own password at the first sign-in.
- **Personal files** on every lab PC as the drive `H:`, with a size limit for each student.
- **Teachers can reset passwords.** Account admins can also move, disable or reset many students at once.

![A student list before it's applied](docs/images/import.png)

![Students, with three selected](docs/images/students.png)

### Lab PCs

- **Live screens** of a room, and a closer view of one PC.
- **Actions** for the whole room or the PCs you tick: lock, send a message, open a website or a program,
  sign out, restart, shut down.
- **Clean after each student.** Their profile is deleted from the PC at sign-out; files on `H:` stay.
- **Programs** from winget's catalog, installed on every PC without anyone at it.
- **Windows updates** go to test PCs first, and to the rest three weeks later or when an admin approves.
- **Works without the network.** A teacher can open the PCs with a code that changes every 10 minutes.
- **Activity log** of sign-ins, programs and sites. It's off until an admin turns it on, which should
  wait for the school's approval.
- **Installing Windows from a USB stick** that answers Setup's questions and can name each PC from a list.

![One PC's screen, live](docs/images/live-view.png)

![The lab's PCs](docs/images/pcs.png)

## How it fits together

```mermaid
flowchart LR
  subgraph server["School server (Docker)"]
    dc["Samba AD<br>accounts, sign-in, H: drives"]
    registry["Registry<br>student lists"]
    pcs["PC server<br>and dashboard"]
    authelia["Authelia<br>web sign-in"]
    webapi["Veyon WebAPI<br>screens"]
  end
  lab["Lab PCs<br>Windows, mlab-agent, Veyon"]
  staff["Teachers and admins"]
  staff --> pcs
  staff -. password .-> authelia
  pcs --> registry --> dc
  authelia --> dc
  pcs --> webapi --> lab
  lab -->|sign-in, files| dc
  lab -->|status, settings| pcs
```

| Folder | What's in it |
| --- | --- |
| [`deploy/`](deploy/README.md) | Setting up the server, installing Windows and joining PCs |
| [`registry/`](registry/README.md) | Student lists, accounts, home folders and password slips |
| [`apps/lab-pcs/`](apps/lab-pcs/README.md) | The Windows agent, the PC server and the [teacher program](apps/lab-pcs/teacher-app/README.md) |
| [`apps/dashboard/`](apps/dashboard/README.md) | The web dashboard |
| [`docs/decisions/`](docs/decisions/README.md) | Why things are the way they are, one decision per file |
| `spikes/` | Early experiments, kept for their findings |

## Setting it up

You need a machine with Ubuntu LTS or Debian, at least 2 GB of memory (6 GB is comfortable), a fixed
address on the school network and a second disk for students' files.

```sh
git clone <this repository> /opt/mlab && cd /opt/mlab
cp deploy/.env.example deploy/.env && chmod 600 deploy/.env
$EDITOR deploy/.env                      # every setting is explained there
sudo deploy/bootstrap.sh --format-homes /dev/disk/by-id/<the disk for students' files>
```

**`--format-homes` erases that disk.** [`deploy/README.md`](deploy/README.md) has the rest: the first
admin, the PCs, backups and moving to another machine.

## Privacy

- Student data stays on the school's server. There's no cloud service behind it.
- For each student it keeps the school number, name, class and account. No national ID numbers, birth
  dates or email addresses.
- Passwords are kept only by Samba AD. Slips hold the first one, so delete their file once they're printed.

## Not done yet

- Signing in to the web apps from outside the school.
- School Wi-Fi sign-in with the same account (802.1X).

## License

[GNU Affero General Public License v3.0](LICENSE). If you run a modified version as a service,
you must offer its source to the service's users.
