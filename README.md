# Server watch

**It checks a company's servers every minute, tries its backups by restoring them, and sends one clear message when something breaks.**

[Version française](README.fr.md). A demonstration by [Fastifo](https://fastifo.com): the company Orvane is invented, and its servers run on your own machine.

![The page during a breakdown: what no longer works, the message that was sent, and 90 days of history](docs/en.png)

## What it changes

- **A message you can act on.** What is broken, since when, and what to do first, written beforehand by the person who knows. One message per breakdown, not one per minute.
- **Backups that have been tried.** Each new backup is really restored, and its rows are counted. A file cut short by a full disk is noticed the same night, not the day you need it.
- **Trouble seen coming.** A certificate about to expire, a disk filling up, a night job that no longer runs.
- **No false alarms.** One failure proves nothing, so it waits for a second one. And when the watch itself is cut off from the network, it accuses nobody.
- **A report every month,** written for people who have never seen a server.

## Try it

You need Linux or a Mac, with Python 3.11 or later, and nothing else.

```bash
git clone https://github.com/fastifo-team/server-watch.git
cd server-watch
python3 app.py
```

Then open http://127.0.0.1:8000 and break a service. Its line turns red, and the page shows the message that the team would receive. Repair it: a second message says how long it lasted.

The websites, the mail server, the backup and the night job of the demonstration are small programs on your machine: they really stop, and the checks really find out. Only the certificate and the disk are played.

![The report of the month: one interruption, and three troubles caught in time](docs/detail-en.png)

## On your servers

Everything is said in one file. Copy [watch.toml](watch.toml), change the addresses, then:

```bash
python3 app.py check watch.toml
```

It says what each service has answered, and writes the pages in the folder `public`.

| It can check | And finds |
|---|---|
| A web page | an error, a slow answer, or a page that has lost its content |
| A certificate | one that is refused, or about to expire |
| A port | a mail server or a database that no longer accepts anybody |
| A disk, here or on another server | one that is filling up, and the day it will be full |
| A backup | none last night, one that cannot be restored, or one that has shrunk by half |
| A scheduled job | silence, when it should have ended |
| Anything else | any plugin written for Nagios works |

The folder [deploy](deploy) holds what makes Linux run it every minute, without the right to write anywhere but in its own folder. The pages it writes are plain files: any web server can show them, best of all one that is not among those watched. `status.json` says the same to other programs.

## When things go wrong

| What happens | What the watch does |
|---|---|
| A check fails once | Nobody is disturbed. A breakdown is believed at the second failure in a row, and dated from the first |
| Everything falls at the same time | One message |
| Its own network is cut | It says so on its page, and blames none of the servers |
| The mail server is what broke | The team's chat gets the message, and the e-mail is kept and tried again |
| A breakdown lasts | It is told again once a day |
| One of the checks crashes | It is reported, and the others go on |

## In your company

We would write the checks and, above all, the “do this first” of each service with the people who repair them today.

Tried for real: web pages, certificates, ports, the restoring of SQLite backups, and e-mail through a small mail server of our own. Written, but not yet tried on real machines: reading a disk through SSH, restoring other databases with your own command, and the two Linux files, which we have only had checked by the system's own tool. There is no sign-in on the pages: your web server decides who can see them.

## Inside

Python, with its standard library only.

| File | What it holds |
|---|---|
| [watch.toml](watch.toml), [settings.py](settings.py) | What is watched and who is told; a mistake in it is explained |
| [probes.py](probes.py) | The checks, one function each |
| [rounds.py](rounds.py) | One round: look at everything, notice what changed |
| [alerts.py](alerts.py) | E-mail, and the chat (Slack, Mattermost, Google Chat) |
| [history.py](history.py), [store.py](store.py) | Interruptions and daily figures, kept in SQLite |
| [publish.py](publish.py), [pages.py](pages.py), [texts.py](texts.py), [words.py](words.py) | The pages and the reports, in English and in French |
| [app.py](app.py), [demo.py](demo.py) | The commands, and the servers that can be broken |
| [web.py](web.py), [i18n.py](i18n.py) | The small base shared by our demonstrations |

`python3 -m unittest` runs the 70 tests.

## Contact

Would you know if last night's backup were empty? [Write to us](https://fastifo.com/contact).

© 2026 Fastifo. You may read and run this code to judge our work. For any other use, [ask us](LICENSE).
