# 0027: Student records: what staff flag stays until it's cleared

- Status: Proposed
- Date: 2026-12-25

## Context

- The activity log (ADR 0008) forgets after 14 days, and teachers see only today of it. Staff want what they found
  unwanted to stay, and to see at once, in the next lesson too, which students need more care.
- This is a lasting record about minors, made by people. Unlike the log, it says what somebody thought of it.

## Decision

- **Each student can have a record ("Takip kayıtları").** An entry is an activity flagged in Etkinlik, or a note of at most 200
  characters. It has the date it was added and who added it.
- **A flagged activity is a copy**, taken by the server from the log. Nobody can write one themselves, and teachers can
  flag only what the log shows them: their rooms, today. The copy stays when the log forgets the original, and when a
  part of the log is switched off.
- **Where it shows**, in amber with the number of entries:
  - Ekranlar: the screen's edge, and those PCs come first
  - Bilgisayarlar: the row, first in the list, and the entries themselves in the PC's panel
  - the student in Öğrenciler and Etkinlik
  - "Takip": every flagged student, the last one first
- **Teachers and admins** see all records, add to them and clear them: one entry, or all of a student's. Admins can clear
  everyone's, for example at the end of a school year. Students, account admins without a lab role, and the PCs don't get them.
- **Cleared means deleted.** Değişiklikler records who flagged or cleared whose record and when, never what it said.
- **No end date.** Entries stay until they're cleared, or until the account is deleted. A disabled account keeps them.
- Only students have records: staff and the shared offline account (ADR 0005) can't be flagged.

## Consequences

- **The school has to decide on this** as it does on the activity log: the purpose, who may look, how long, and how students
  and parents are told. They can ask to see their entries. Unlike the log it has no switch: with nothing flagged there's nothing.
- Entries can outlive the reason for them. Someone should clear them each year.
- The log's own rule, that switching a part off deletes all of it, doesn't reach the copies. If the school says no to the
  log, clear them too.
- Amber edges can be seen by the class when a teacher shows Ekranlar on a projector.
- Backups keep cleared entries until those backups are gone.
- Reading a record isn't recorded, unlike reading the log: it's on screen all the time.

## Tested

With two students signed in on VMs, in a real browser (2026-12-25):

- An admin flagged an activity: that student's screen got the amber edge and moved in front of the other PC's, and its row came
  first in Bilgisayarlar. A note was added from the live view, and both entries showed in the PC's panel with their dates.
- A teacher saw both, cleared one, then the rest; the mark went and the screens were back in their order.
- The log showed background programs, such as OneDrive's installer, as opened by the student. Look at what an entry is before
  flagging it.
