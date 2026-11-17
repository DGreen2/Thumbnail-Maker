# FIRST Thumbnail Maker

Makes one 1920x1080 preview thumbnail per match for **FRC** and **FTC** events: the event name/date, the match
(QUALS / PLAYOFF / FINALS and its number), the red and blue alliances, and the FIRST program logo.

- **FRC**: reads the schedule CSV exported from FMS (3 teams per alliance).
- **FTC**: reads the schedule from the scoring system's API over the network, or from saved JSON files (2 teams per alliance).

It is standalone: it does not depend on the YouTube uploader. The thumbnails are named so the uploader's thumbnail
watcher can pick them up (see [Output](#output)).

## Setup (once per PC)

Requires Python 3.12 or newer (<https://www.python.org/downloads/>, tick "py launcher" / "Add to PATH").

1. Double-click **`setup_thumbnails.bat`**. It creates a local `.venv` and installs the one dependency (Pillow).
   If the install fails on an SSL-inspecting network (school/corporate Wi-Fi), it automatically retries using the
   Windows certificate store; if that also fails, try a different network such as a phone hotspot.
2. Double-click **`Make Thumbnails.bat`** to open the window. (If setup hasn't been run, it tells you to run it.)

The `.venv` only works on the PC it was made on, so don't copy it to another PC: copy everything else and run
`setup_thumbnails.bat` there. It is excluded from git by `.gitignore`, as is `thumbnail_maker_settings.json`
(your saved paths and event text).

## Using the window

Pick **FRC** or **FTC** with the buttons at the top. Each program remembers its own settings (source, folder, event text),
and the program you used last is selected next time.

Common to both:

| Setting | What it does |
| --- | --- |
| Save thumbnails in | Your recordings folder. Defaults to `%USERPROFILE%\OBS\FRC Match Recordings` (FRC) or `...\FTC Match Recordings` (FTC). |
| Event text box | Shown top left, one line per row: event name, location, date. |
| Re-make thumbnails that already exist | Off by default, so re-running never rewrites existing files. Tick it to replace them (e.g. after a schedule correction). |
| Only make matches from number | Skips earlier matches (blank = all). |
| Make thumbnails | Makes one thumbnail per match. |
| Custom thumbnail... | Ceremony-style thumbnail (opening ceremonies, alliance selection, awards): your own big text plus the event text and logo. Saved as `Thumbnail - <your text>.jpg`. |
| Open output folder / Clear console | What they say. |

A match is skipped if its thumbnail is already in the recordings folder, or if the match (video or images) is in the
`Uploaded` folder inside it, so you can safely run it again as the schedule or bracket fills in.

### FRC

1. Export the schedule from FMS as CSV (the qualification export, and later the playoff export).
2. Choose the CSV with **Browse...** and click **Make thumbnails**. Qualification vs playoff rows are detected
   automatically, so the same window handles both files.
3. Playoff matches whose teams aren't set yet are skipped. Export the playoff schedule again as the bracket fills in and
   run it again.

### FTC

There is no schedule export from the FTC scoring system, so the maker reads its API directly.

1. Enter the **scoring system address**. On the scoring laptop itself that is `localhost:8080`; from another laptop
   (e.g. the stream laptop) use the scoring laptop's IP, such as `192.168.1.20:8080`. Both laptops must be on the same
   network, and the scoring laptop's firewall must allow port 8080.
2. Enter the **event code** (the part of the scoring system's URL after `/event/`, e.g. `dg_test`).
3. Click **Test connection**. It reports how many qualification and playoff matches it found.
4. Click **Make thumbnails**.

It reads two API addresses (shown in the window, with your event code filled in):

- Qualification: `http://<address>/api/v1/events/<event code>/matches/`
- Playoff: `http://<address>/api/v2/events/<event code>/elims/`

If the playoffs haven't been set up yet, the qualification thumbnails are still made and the log says there is no
playoff schedule yet. Playoff matches use the alliance's captain and first pick (the two teams that play); if an
alliance has a third team the log mentions it.

**Backup if the scoring computer can't be reached** (different network, firewall, etc.):

1. On the scoring laptop, open the two addresses above in a browser (use `localhost:8080`) and save each page
   as a `.json` file with Ctrl+S.
2. Copy the files to the stream laptop, click **Make from JSON file(s)...**, and select both files (one file also works).

## Output

For each match, in the recordings folder:

- `Qualification 12 - Preview.jpg`
- `Playoff 7 - Preview.jpg`
- custom: `Thumbnail - ALLIANCE SELECTION.jpg`

Images are saved as JPEG and recompressed if needed to stay under YouTube's 2 MB thumbnail limit.

## Command line

Run these with the venv's Python (`.venv\Scripts\python.exe`). With no arguments, the window opens.

```
# FRC
.venv\Scripts\python.exe thumbnail_maker.py schedule.csv --out "C:\path\to\folder" --event "Event name" --event "Location" --event "Date"

# FTC, live from the scoring system
.venv\Scripts\python.exe thumbnail_maker.py --program ftc --host 192.168.1.20:8080 --event-code dg_test --out "C:\path\to\folder" --event "Event name"

# FTC, from saved JSON files
.venv\Scripts\python.exe thumbnail_maker.py --json q.json --json e.json --out "C:\path\to\folder"
```

Other options: `--replace` (re-make existing), `--from N` (only matches numbered N and up),
`--custom "LINE 1" --custom "LINE 2"` (custom thumbnail, add `--program ftc` for the FTC logo).
`--program` is inferred (`ftc` if `--event-code` or `--json` is given, otherwise `frc`).

## Files

| File | Purpose |
| --- | --- |
| `thumbnail_maker.py` | The program (window and command line). |
| `Make Thumbnails.bat` | Opens the window using the local `.venv`. |
| `setup_thumbnails.bat`, `make_ca_bundle.py`, `requirements.txt` | One-time setup (venv + Pillow, with the SSL fallback). |
| `images/` | Program logos: `FIRSTRobotics_IconVert_RGB.png` (FRC) and `FIRSTTech_IconVert_RGB.png` (FTC), from FIRST's [brand page](https://www.firstinspires.org/about/brand). They are for official team, event, or program use. |
| `thumbnail_maker_settings.json` | Saved settings; created automatically, not in git. |

## Adding another program

Everything that differs between programs (teams per alliance, logo, default folder) is in the `PROFILES` table at the top
of `thumbnail_maker.py`. A new program needs a profile entry, a parser that returns the same match format as
`parse_frc_schedule` / `parse_ftc_matches`, and a logo in `images/`.

## Known limits

- FTC **finals** match names haven't been checked against a real event yet. Anything not named `Q#` or `M#` is treated as
  a playoff match (labelled FINALS if the name starts with F), so check those thumbnails.
