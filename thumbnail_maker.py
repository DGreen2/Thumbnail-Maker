"""FIRST thumbnail maker (FRC and FTC).

Writes one 1920x1080 JPEG thumbnail per match, named so the thumbnail watcher / uploader pick them up:
    Qualification 12 - Preview.jpg      Playoff 7 - Preview.jpg

  FRC: reads the match schedule exported from FMS (CSV); 3 teams per alliance.
  FTC: fetches the schedule from the scoring system's API over the network; 2 teams per alliance.

Playoff matches that have no teams yet (the bracket fills in as the event goes) are skipped; run it again later.

Run with no arguments for the window, or from a terminal:
    python thumbnail_maker.py schedule.csv --out "C:\\path\\to\\folder" --event "Event name" --event "Date"
    python thumbnail_maker.py --program ftc --host 192.168.1.20:8080 --event-code dg_test --out "C:\\path"
"""
import argparse
import csv
import json
import os
import re
import sys
import urllib.error
import urllib.request

from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
SETTINGS = os.path.join(HERE, "thumbnail_maker_settings.json")
MAX_BYTES = 2 * 1024 * 1024           # YouTube's thumbnail size limit
VIDEO_EXTS = (".mp4", ".mkv", ".mov", ".flv")

RED, BLUE = "#ED1C24", "#0066B3"
W, H = 1920, 1080
BOXES_TOP, BOXES_HEIGHT, BOX_GAP_X, BOX_GAP_Y, BOX_W = 60, 530, 60, 40, 370   # team box column: fixed height, split by team count

# Everything that differs between programs lives here. Add a program by adding an entry (and a parser).
PROFILES = {
    "frc": {
        "title": "FRC",
        "teams": 3,                                           # teams per alliance
        "logos": ("FIRSTRobotics_IconVert_RGB.png",),         # first one found in images/ is used
        "default_out": r"%USERPROFILE%\OBS\FRC Match Recordings",
    },
    "ftc": {
        "title": "FTC",
        "teams": 2,
        "logos": ("FIRSTTech_IconVert_RGB.png", "FIRSTRobotics_IconVert_RGB.png"),   # drop the FTC logo in images/
        "default_out": r"%USERPROFILE%\OBS\FTC Match Recordings",
    },
}
FTC_DEFAULT_HOST = "localhost:8080"


def logo_path(program):
    for name in PROFILES[program]["logos"]:
        p = os.path.join(HERE, "images", name)
        if os.path.exists(p):
            return p
    return None


def font(bold, size):
    for name in (("arialbd.ttf" if bold else "arial.ttf"), "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


# ---------------- reading the schedule ----------------
# Every source returns (matches, notes). Each match:
#   {'name': 'Qualification 12', 'seq': 12, 'top': 'QUALS', 'number': '12', 'red': [teams], 'blue': [teams]}
def team(value):
    """'369*' (surrogate) -> '369'; '' / 0 / anything that isn't a number -> None"""
    value = str(value if value is not None else "").strip().rstrip("*").strip()
    return value if value.isdigit() and int(value) > 0 else None


def parse_frc_schedule(path):
    """FMS schedule export (CSV), qualification or playoff."""
    matches, notes = [], []
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.reader(f))
    for row in rows[1:]:
        if len(row) < 10:
            continue
        label = row[3].strip()
        if m := re.fullmatch(r"Qualification (\d+)", label):
            name, top, number = f"Qualification {m.group(1)}", "QUALS", m.group(1)
            seq = int(number)
        elif m := re.search(r"\(#(\d+)\)\s*$", label):            # "Match 3 (R1) (#3)", "Final 1 (#14)"
            n = seq = int(m.group(1))
            name = f"Playoff {n}"
            if label.startswith("Final"):
                top, number = "FINALS", ("3" if "Tiebreaker" in label else re.search(r"\d+", label).group())
            else:
                top, number = "PLAYOFF", str(n)
        else:
            continue                                             # lunch, breaks, footer text
        blue, red = [team(c) for c in row[4:7]], [team(c) for c in row[7:10]]
        if None in blue + red:
            notes.append(f"skipped {name}: teams not set yet")
            continue
        matches.append({"name": name, "seq": seq, "top": top, "number": number, "red": red, "blue": blue})
    return matches, notes


def ftc_urls(host, event_code):
    """The scoring system's two schedule endpoints: qualification matches, and playoff (elimination) matches."""
    host = host.strip().rstrip("/")
    if not re.match(r"https?://", host, re.I):
        host = "http://" + host
    code = event_code.strip()
    return {"qualification": f"{host}/api/v1/events/{code}/matches/",
            "playoff": f"{host}/api/v2/events/{code}/elims/"}


def ftc_url(host, event_code):
    return ftc_urls(host, event_code)["qualification"]


def fetch_ftc_json(host, event_code, kind="qualification", timeout=6):
    url = ftc_urls(host, event_code)[kind]
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"scoring system answered {e.code} for {url} (check the event code)") from None
    except (urllib.error.URLError, OSError) as e:
        raise RuntimeError(f"could not reach {url}: {getattr(e, 'reason', e)}") from None
    except ValueError:
        raise RuntimeError(f"{url} did not return JSON") from None


def ftc_alliance(side):
    """Qualification matches list 'team1'/'team2'. Playoff matches list the alliance: 'captain', 'pick1' and 'pick2'
    (-1 when not used); the two teams that play are the captain and first pick."""
    if "team1" in side:
        return [team(side.get("team1")), team(side.get("team2"))]
    return [team(side.get("captain")), team(side.get("pick1"))]


def parse_ftc_matches(data):
    """JSON from the FTC scoring system, qualification ({'matches': [{'matchName': 'Q1', 'matchNumber': 1,
    'red': {'team1': 3006, 'team2': 4174, ...}, ...}]}) or playoff (matchName 'M1', alliances with captain / pick1)."""
    matches, notes = [], []
    for m in data.get("matches", []):
        label = str(m.get("matchName", "")).strip()
        seq = int(m.get("matchNumber") or 0)
        if q := re.fullmatch(r"Q(\d+)", label, re.I):
            name, top, number = f"Qualification {q.group(1)}", "QUALS", q.group(1)
            seq = int(q.group(1))
        elif p := re.fullmatch(r"M(\d+)", label, re.I):           # playoff matches: M1, M2, ...
            name, top, number = f"Playoff {p.group(1)}", "PLAYOFF", p.group(1)
            seq = int(p.group(1))
        elif label:                                               # anything else (finals naming not seen yet)
            name = f"Playoff {label}"
            top, number = ("FINALS", label) if label.upper().startswith("F") else ("PLAYOFF", label)
        else:
            continue
        red, blue = ftc_alliance(m.get("red", {})), ftc_alliance(m.get("blue", {}))
        if None in red + blue:
            notes.append(f"skipped {name}: teams not set yet")
            continue
        for side in (m.get("red", {}), m.get("blue", {})):
            if team(side.get("pick2")):
                notes.append(f"{name}: alliance has a third team ({team(side.get('pick2'))}); showing captain and first pick only")
                break
        matches.append({"name": name, "seq": seq, "top": top, "number": number, "red": red, "blue": blue})
    return matches, notes


def fetch_ftc(host, event_code):
    """Qualification schedule (required) plus playoff schedule (optional: not there until the playoffs are set up)."""
    matches, notes = parse_ftc_matches(fetch_ftc_json(host, event_code, "qualification"))
    try:
        more, more_notes = parse_ftc_matches(fetch_ftc_json(host, event_code, "playoff"))
        matches, notes = matches + more, notes + more_notes
    except RuntimeError as e:
        notes.append(f"no playoff schedule yet ({e})")
    return matches, notes


def load_ftc_files(paths):
    """Backup when the scoring computer can't be reached: JSON files saved from the scoring system's API pages."""
    matches, notes = [], []
    for path in paths:
        try:
            with open(path, encoding="utf-8-sig") as f:
                more, more_notes = parse_ftc_matches(json.load(f))
        except (OSError, ValueError, AttributeError) as e:
            raise RuntimeError(f"could not read {os.path.basename(path)}: {e}") from None
        if not more and not more_notes:
            notes.append(f"{os.path.basename(path)}: no matches found in this file")
        matches, notes = matches + more, notes + more_notes
    return matches, notes


def load_matches(program, source, host=None, event_code=None, files=None):
    """source = schedule CSV path (FRC); for FTC the scoring system at host / event_code is read, or the JSON files."""
    if program == "ftc":
        return load_ftc_files(files) if files else fetch_ftc(host, event_code)
    return parse_frc_schedule(source)


# ---------------- drawing ----------------
def fit_font(draw, text, bold, size, max_width, min_size=36):
    while size > min_size and draw.textlength(text, font=font(bold, size)) > max_width:
        size -= 4
    return font(bold, size)


def draw_logo(img, program, cx, cy, width):
    path = logo_path(program)
    if path:
        logo = Image.open(path).convert("RGBA")
        logo = logo.resize((width, int(logo.height * width / logo.width)))
        img.alpha_composite(logo, (cx - logo.width // 2, cy - logo.height // 2))


def draw_lines(draw, lines, cy, size, bold, gap, max_width=880, min_size=36):
    """Centered block of text lines (x=480) around height cy; each line shrinks to fit."""
    fonts = [fit_font(draw, l, bold, size, max_width, min_size) for l in lines]
    y = cy - (sum(f.size for f in fonts) + gap * (len(lines) - 1)) // 2
    for l, f in zip(lines, fonts):
        draw.text((480, y), l, font=f, fill="black", anchor="mt")
        y += f.size + gap


def event_block(draw, event_lines, cy=270):
    """Event name / location / date, top left. Smaller type as lines are added."""
    lines = [l for l in event_lines if l.strip()]
    if lines:
        draw_lines(draw, lines, cy, 96 if len(lines) <= 2 else 80 if len(lines) == 3 else 64, False, 14)
    return bool(lines)


def render(match, event_lines, program="frc"):
    img = Image.new("RGBA", (W, H), "white")
    draw = ImageDraw.Draw(img)

    draw_logo(img, program, 1450, 835, 520)       # FIRST logo, bottom right
    event_block(draw, event_lines)

    # team numbers: red column, blue column. The column keeps the same height whatever the team count
    # (FRC: 3 boxes, FTC: 2 taller boxes) so the layout stays balanced.
    n = len(match["red"])
    box_h = (BOXES_HEIGHT - BOX_GAP_Y * (n - 1)) // n
    team_size = 112 if n >= 3 else 150
    for color, x0, teams in ((RED, 1040, match["red"]), (BLUE, 1040 + BOX_W + BOX_GAP_X, match["blue"])):
        for i, t in enumerate(teams):
            y0 = BOXES_TOP + (box_h + BOX_GAP_Y) * i
            draw.rounded_rectangle((x0, y0, x0 + BOX_W, y0 + box_h), fill=color, radius=18)
            draw.text((x0 + BOX_W // 2, y0 + box_h // 2), t, font=fit_font(draw, t, True, team_size, BOX_W - 30),
                      fill="white", anchor="mm")

    # match label + big number, bottom left
    draw.text((480, 690), match["top"], font=font(True, 100), fill="black", anchor="md")
    draw.text((480, 690), match["number"], font=fit_font(draw, match["number"], False, 340, 880), fill="black", anchor="mt")
    return img.convert("RGB")


def render_custom(text_lines, event_lines, program="frc"):
    """Ceremony-style thumbnail (opening ceremonies, alliance selection, awards...): event text and your own big text
    on the left, the FIRST logo centered on the right."""
    img = Image.new("RGBA", (W, H), "white")
    draw = ImageDraw.Draw(img)
    draw_logo(img, program, 1440, 540, 640)
    has_event = event_block(draw, event_lines)
    lines = [l.strip() for l in text_lines if l.strip()]
    size = 170 if len(lines) <= 2 else 130 if len(lines) == 3 else 100
    draw_lines(draw, lines, 760 if has_event else 540, size, True, 10)
    return img.convert("RGB")


def custom_name(text_lines):
    """'Thumbnail - ALLIANCE SELECTION.jpg' (characters Windows doesn't allow in file names are dropped)"""
    text = re.sub(r'[\\/:*?"<>|]+', "", " ".join(l.strip() for l in text_lines if l.strip()))
    text = re.sub(r"\s+", " ", text).strip()
    return f"Thumbnail - {text}.jpg" if text else None


def save_jpeg(img, path):
    for quality in (92, 85, 75, 60):
        img.save(path, "JPEG", quality=quality)
        if os.path.getsize(path) <= MAX_BYTES:
            return


def uploaded_names(out_dir):
    """Lower-case file names in the 'Uploaded' folder inside the output folder (Windows ignores the capital U)."""
    try:
        for entry in os.scandir(out_dir):
            if entry.is_dir() and entry.name.lower() == "uploaded":
                return {f.lower() for f in os.listdir(entry.path)}
    except OSError:
        pass
    return set()


def already_uploaded(name, files):
    """True if the match's video ('Playoff 3.mp4') or its images ('Playoff 3 - Preview.jpg') were moved to Uploaded.
    'Playoff 1' does not match 'Playoff 10'."""
    n = name.lower()
    return any(f.startswith(n + " - ") or (f.startswith(n + ".") and f.endswith(VIDEO_EXTS)) for f in files)


def already_uploaded_file(out_dir, filename):
    return filename.lower() in uploaded_names(out_dir)


def generate(matches, notes, out_dir, event_lines, replace=False, log=print, start_at=None, program="frc"):
    """A match is skipped if it is already in the Uploaded folder, or if its thumbnail is already sitting in the output
    folder (unless replace=True)."""
    os.makedirs(out_dir, exist_ok=True)
    done_files = uploaded_names(out_dir)
    made = 0
    already, before, kept = [], [], []
    for m in matches:
        if start_at and m["seq"] < start_at:
            before.append(m["name"])
            continue
        if already_uploaded(m["name"], done_files):
            already.append(m["name"])
            continue
        path = os.path.join(out_dir, f"{m['name']} - Preview.jpg")
        if os.path.exists(path) and not replace:
            kept.append(m["name"])
            continue
        save_jpeg(render(m, event_lines, program), path)
        made += 1
    if already:
        log(f"already uploaded (found in the Uploaded folder), skipped: {', '.join(already)}")
    if kept:
        log(f"thumbnail already in the recordings folder, left as is: {', '.join(kept)}")
    if before:
        log(f"before start number {start_at}, skipped {len(before)} match(es)")
    for n in notes:
        log(n)
    log(f"done: {made} thumbnail(s) written to {out_dir}")
    return made


def generate_custom(text_lines, out_dir, event_lines, replace=False, log=print, program="frc"):
    name = custom_name(text_lines)
    if not name:
        log("nothing to make: type the text for the thumbnail first")
        return 0
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, name)
    if (os.path.exists(path) or already_uploaded_file(out_dir, name)) and not replace:
        log(f"{name} already exists (in the recordings or Uploaded folder), left as is; tick 'Re-make...' to replace it")
        return 0
    save_jpeg(render_custom(text_lines, event_lines, program), path)
    log(f"done: {name} written to {out_dir}")
    return 1


# ---------------- settings ----------------
def load_settings():
    """{'program': 'frc', 'frc': {schedule, out, event}, 'ftc': {host, code, out, event}}.
    The old flat file (schedule/out/event at the top level) is read as the FRC settings."""
    try:
        with open(SETTINGS, encoding="utf-8") as f:
            s = json.load(f)
    except (OSError, ValueError):
        s = {}
    if not isinstance(s, dict):
        s = {}
    if "frc" not in s and any(k in s for k in ("schedule", "out", "event")):
        s = {"program": "frc", "frc": {k: s[k] for k in ("schedule", "out", "event") if k in s}}
    return s


def save_settings(s):
    try:
        with open(SETTINGS, "w", encoding="utf-8") as f:
            json.dump(s, f, indent=2)
    except OSError:
        pass


# ---------------- window ----------------
def run_gui():
    import tkinter as tk
    from tkinter import filedialog, messagebox, scrolledtext

    settings = load_settings()
    root = tk.Tk()
    root.title("FIRST thumbnail maker")
    root.geometry("740x620")
    pad = {"padx": 8, "pady": 4}

    program = tk.StringVar(value=settings.get("program") if settings.get("program") in PROFILES else "frc")
    schedule = tk.StringVar()
    host = tk.StringVar()
    code = tk.StringVar()
    out = tk.StringVar()
    overwrite = tk.BooleanVar(value=False)
    current = [program.get()]        # which program the widgets currently show

    # --- program toggle
    top = tk.Frame(root)
    top.grid(row=0, column=0, columnspan=3, sticky="w", **pad)
    tk.Label(top, text="Program:", font=("Segoe UI", 11, "bold")).pack(side="left")
    for key, prof in PROFILES.items():
        tk.Radiobutton(top, text=prof["title"], value=key, variable=program, indicatoron=False, width=8,
                       font=("Segoe UI", 11, "bold"), command=lambda: switch()).pack(side="left", padx=4)

    # --- source: FRC = CSV chooser, FTC = scoring system address (the two frames swap in place)
    source = tk.Frame(root)
    source.grid(row=1, column=0, columnspan=3, sticky="we")
    source.columnconfigure(0, weight=1)

    frc_box = tk.Frame(source)
    frc_box.columnconfigure(0, weight=1)
    tk.Label(frc_box, text="Schedule CSV (qualification or playoff export from FMS)").grid(row=0, column=0, columnspan=2, sticky="w", **pad)
    tk.Entry(frc_box, textvariable=schedule).grid(row=1, column=0, sticky="we", **pad)
    tk.Button(frc_box, text="Browse...", command=lambda: pick_schedule()).grid(row=1, column=1, **pad)

    ftc_box = tk.Frame(source)
    ftc_box.columnconfigure(1, weight=1)
    tk.Label(ftc_box, text="Scoring system address (control laptop, e.g. 192.168.1.20:8080)").grid(row=0, column=0, columnspan=3, sticky="w", **pad)
    tk.Entry(ftc_box, textvariable=host).grid(row=1, column=0, columnspan=3, sticky="we", **pad)
    tk.Label(ftc_box, text="Event code").grid(row=2, column=0, sticky="w", **pad)
    tk.Entry(ftc_box, textvariable=code, width=24).grid(row=2, column=1, sticky="w", **pad)
    tk.Button(ftc_box, text="Test connection", command=lambda: test_connection()).grid(row=2, column=2, **pad)
    tk.Label(ftc_box, text="Backup if the scoring computer can't be reached: open these two addresses in a browser on the control\n"
                           "laptop, save each page as a .json file (Ctrl+S), then use 'Make from JSON file(s)...' and pick both files.",
             justify="left").grid(row=3, column=0, columnspan=3, sticky="w", **pad)
    api_urls = tk.Text(ftc_box, height=2, font=("Consolas", 9), wrap="none", background="#f0f0f0", relief="flat")
    api_urls.grid(row=4, column=0, columnspan=2, sticky="we", **pad)
    tk.Button(ftc_box, text="Make from JSON file(s)...", command=lambda: go_from_files()).grid(row=4, column=2, **pad)

    def refresh_urls(*_):
        urls = ftc_urls("localhost:8080", code.get() or "<event code>")     # as typed on the control laptop itself
        api_urls.configure(state="normal")
        api_urls.delete("1.0", "end")
        api_urls.insert("1.0", f"Qualification: {urls['qualification']}\nPlayoff:       {urls['playoff']}")
        api_urls.configure(state="disabled")
    code.trace_add("write", refresh_urls)
    refresh_urls()

    tk.Label(root, text="Save thumbnails in (your recordings folder)").grid(row=2, column=0, columnspan=3, sticky="w", **pad)
    tk.Entry(root, textvariable=out).grid(row=3, column=0, columnspan=2, sticky="we", **pad)
    tk.Button(root, text="Browse...", command=lambda: pick_out()).grid(row=3, column=2, **pad)
    tk.Label(root, text="Shown top left, one line per row: event name, location, date").grid(
        row=4, column=0, columnspan=3, sticky="w", **pad)
    event = tk.Text(root, height=4, font=("Segoe UI", 11))
    event.grid(row=5, column=0, columnspan=3, sticky="we", **pad)
    tk.Checkbutton(root, text="Re-make thumbnails that already exist (otherwise ones already in the recordings folder are left as they are)",
                   variable=overwrite).grid(row=6, column=0, columnspan=3, sticky="w", **pad)
    start_row = tk.Frame(root)
    start_row.grid(row=7, column=0, columnspan=3, sticky="w", **pad)
    tk.Label(start_row, text="Only make matches from number").pack(side="left")
    start_at = tk.Entry(start_row, width=5)
    start_at.pack(side="left", padx=4)
    tk.Label(start_row, text="on (blank = all). Matches already moved to the 'Uploaded' folder are always skipped.").pack(side="left")
    log = scrolledtext.ScrolledText(root, height=12, font=("Consolas", 10), state="disabled")
    log.grid(row=9, column=0, columnspan=3, sticky="nsew", **pad)
    root.columnconfigure(0, weight=1)
    root.rowconfigure(9, weight=1)

    def say(text):
        log.configure(state="normal")
        log.insert("end", text + "\n")
        log.see("end")
        log.configure(state="disabled")
        root.update_idletasks()

    # --- per-program settings: each program keeps its own source, folder and event text
    def stash(prog):
        entry = settings.setdefault(prog, {})
        entry["out"] = out.get()
        entry["event"] = "\n".join(event.get("1.0", "end").splitlines())
        if prog == "frc":
            entry["schedule"] = schedule.get()
        else:
            entry["host"], entry["code"] = host.get(), code.get()

    def show(prog):
        entry = settings.get(prog, {})
        out.set(entry.get("out") or os.path.expandvars(PROFILES[prog]["default_out"]))
        event.delete("1.0", "end")
        event.insert("1.0", entry.get("event", "Event Name\nLocation\nDate"))
        if prog == "frc":
            schedule.set(entry.get("schedule", ""))
            ftc_box.grid_forget()
            frc_box.grid(row=0, column=0, sticky="we")
        else:
            host.set(entry.get("host", FTC_DEFAULT_HOST))
            code.set(entry.get("code", ""))
            frc_box.grid_forget()
            ftc_box.grid(row=0, column=0, sticky="we")
        current[0] = prog

    def switch():
        stash(current[0])
        show(program.get())
        root.title(f"FIRST thumbnail maker - {PROFILES[program.get()]['title']}")

    def pick_schedule():
        p = filedialog.askopenfilename(title="Schedule CSV from FMS", filetypes=[("CSV", "*.csv"), ("All files", "*.*")],
                                       initialdir=os.path.dirname(schedule.get()) or HERE)
        if p:
            schedule.set(p)

    def pick_out():
        p = filedialog.askdirectory(title="Where to save the thumbnails", initialdir=out.get() or HERE)
        if p:
            out.set(os.path.normpath(p))

    def test_connection():
        say(f"--- testing {ftc_url(host.get(), code.get())}")
        try:
            matches, notes = fetch_ftc(host.get(), code.get())
        except Exception as error:
            say(f"ERROR: {error}")
            return
        quals = sum(1 for m in matches if m["top"] == "QUALS")
        say(f"connected: {len(matches)} match(es) with teams ({quals} qualification, {len(matches) - quals} playoff)")
        for n in notes:
            say(n)

    def go_from_files():
        paths = filedialog.askopenfilenames(title="Saved scoring system JSON file(s) (qualification and/or playoff)",
                                            filetypes=[("JSON", "*.json"), ("All files", "*.*")])
        if paths:
            go(files=list(paths))

    def go(files=None):
        prog = program.get()
        if prog == "frc" and not os.path.isfile(schedule.get()):
            messagebox.showerror("FIRST thumbnail maker", "Choose the schedule CSV first.")
            return
        if prog == "ftc" and not files and not (host.get().strip() and code.get().strip()):
            messagebox.showerror("FIRST thumbnail maker", "Enter the scoring system address and the event code first.")
            return
        lines = event.get("1.0", "end").splitlines()
        first = start_at.get().strip()
        if first and not first.isdigit():
            messagebox.showerror("FIRST thumbnail maker", "'Only make matches from number' must be a number (or blank).")
            return
        stash(prog)
        settings["program"] = prog
        save_settings(settings)
        if files:
            say(f"--- FTC: {', '.join(os.path.basename(f) for f in files)}")
        else:
            say(f"--- {prog.upper()}: {os.path.basename(schedule.get()) if prog == 'frc' else host.get() + ' / ' + code.get()}")
        try:
            matches, notes = load_matches(prog, schedule.get(), host.get(), code.get(), files)
            generate(matches, notes, out.get(), lines, overwrite.get(), say, int(first) if first else None, prog)
        except Exception as error:
            say(f"ERROR: {error}")
            messagebox.showerror("FIRST thumbnail maker", f"Could not make thumbnails:\n{error}")

    def open_out():
        if os.path.isdir(out.get()):
            os.startfile(out.get())

    def clear_console():
        log.configure(state="normal")
        log.delete("1.0", "end")
        log.configure(state="disabled")

    def custom_dialog():
        dlg = tk.Toplevel(root)
        dlg.title("Custom thumbnail")
        dlg.transient(root)
        dlg.grab_set()
        dlg.geometry("520x300")
        tk.Label(dlg, text="Text for the left side, one line per row (e.g. ALLIANCE / SELECTION).\n"
                           "Saved as 'Thumbnail - <your text>.jpg'. The event lines from the main window go above it.",
                 justify="left").pack(anchor="w", padx=10, pady=(10, 4))
        box = tk.Text(dlg, height=5, font=("Segoe UI", 14, "bold"))
        box.pack(fill="x", padx=10, pady=4)
        box.focus_set()

        def create():
            lines = box.get("1.0", "end").splitlines()
            if not custom_name(lines):
                messagebox.showerror("Custom thumbnail", "Type the text for the thumbnail first.", parent=dlg)
                return
            say(f"--- custom: {' / '.join(l.strip() for l in lines if l.strip())}")
            try:
                generate_custom(lines, out.get(), event.get("1.0", "end").splitlines(), overwrite.get(), say, program.get())
            except Exception as error:
                say(f"ERROR: {error!r}")
                messagebox.showerror("Custom thumbnail", f"Could not make the thumbnail:\n{error}", parent=dlg)
                return
            dlg.destroy()

        row = tk.Frame(dlg)
        row.pack(anchor="w", padx=10, pady=8)
        tk.Button(row, text="Create thumbnail", command=create, font=("Segoe UI", 11, "bold")).pack(side="left", padx=4)
        tk.Button(row, text="Cancel", command=dlg.destroy).pack(side="left", padx=4)

    buttons = tk.Frame(root)
    buttons.grid(row=8, column=0, columnspan=3, sticky="w", **pad)
    tk.Button(buttons, text="Make thumbnails", command=lambda: go(), font=("Segoe UI", 11, "bold")).pack(side="left", padx=4)
    tk.Button(buttons, text="Custom thumbnail...", command=custom_dialog).pack(side="left", padx=4)
    tk.Button(buttons, text="Open output folder", command=open_out).pack(side="left", padx=4)
    tk.Button(buttons, text="Clear console", command=clear_console).pack(side="left", padx=4)

    show(program.get())
    root.title(f"FIRST thumbnail maker - {PROFILES[program.get()]['title']}")
    root.mainloop()


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("schedule", nargs="?", help="FRC: schedule CSV exported from FMS (omit to open the window)")
    p.add_argument("--program", choices=sorted(PROFILES), help="frc (default when a CSV is given) or ftc")
    p.add_argument("--host", default=FTC_DEFAULT_HOST, help="FTC: scoring system address, e.g. 192.168.1.20:8080")
    p.add_argument("--event-code", help="FTC: event code used by the scoring system, e.g. dg_test")
    p.add_argument("--json", action="append", help="FTC: saved scoring system JSON file instead of the live system (repeat)")
    p.add_argument("--out", help="folder for the thumbnails")
    p.add_argument("--event", action="append", default=[], help="event text line, repeat for more lines")
    p.add_argument("--replace", dest="replace_all", action="store_true",
                   help="re-make thumbnails that already exist in the output folder (default: leave them)")
    p.add_argument("--from", dest="start_at", type=int, help="only make matches numbered from this number on")
    p.add_argument("--custom", action="append", help="make a custom thumbnail instead; one --custom per line of text")
    a = p.parse_args()
    prog = a.program or ("ftc" if a.event_code or a.json else "frc")
    out = os.path.expandvars(a.out or PROFILES[prog]["default_out"])
    if a.custom:
        generate_custom(a.custom, out, a.event, a.replace_all, program=prog)
    elif not a.schedule and not a.event_code and not a.json:
        run_gui()
    else:
        if prog == "ftc" and not (a.event_code or a.json):
            p.error("--event-code (or --json) is required for ftc")
        matches, notes = load_matches(prog, a.schedule, a.host, a.event_code, a.json)
        generate(matches, notes, out, a.event, a.replace_all, start_at=a.start_at, program=prog)


if __name__ == "__main__":
    main()
