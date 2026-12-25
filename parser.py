"""Parse a STUMPS match-report PDF into structured rows."""
import re
import pdfplumber

DISMISSAL_KEYS = {"b", "c", "lbw", "st", "run", "not", "retired"}


def _meta_value(lines, label):
    for l in lines:
        if l.startswith(label + " "):
            return l[len(label) + 1:].strip()
    return ""


def _parse_dismissal(prefix):
    tokens = prefix.split()
    split_at = len(tokens)
    for i, t in enumerate(tokens):
        if t in DISMISSAL_KEYS:
            split_at = i
            break
    player = " ".join(tokens[:split_at]).strip()
    d = " ".join(tokens[split_at:]).strip()

    if d.startswith("not out"):
        return player, "not out", "", ""
    if d.startswith("run out"):
        m = re.search(r"\(([^)]+)\)", d)
        return player, "run out", "", (m.group(1).strip() if m else "")
    if d.startswith("retired"):
        return player, "other", "", ""
    m = re.match(r"^c (?:and|&) b (.+)$", d)
    if m:
        return player, "caught & bowled", m.group(1).strip(), m.group(1).strip()
    m = re.match(r"^c (.+) b (.+)$", d)
    if m:
        return player, "caught", m.group(2).strip(), m.group(1).strip()
    m = re.match(r"^st (.+) b (.+)$", d)
    if m:
        return player, "stumped", m.group(2).strip(), m.group(1).strip()
    m = re.match(r"^lbw (?:b )?(.+)$", d)
    if m:
        return player, "lbw", m.group(1).strip(), ""
    m = re.match(r"^b (.+)$", d)
    if m:
        return player, "bowled", m.group(1).strip(), ""
    return player, "other", "", ""


def _match_team(name, team_a, team_b):
    """Map a scorecard header's team name onto the summary's team_a / team_b, so both
    innings use exactly the same names (and the right side is kept when saving)."""
    import difflib
    if not (team_a or team_b):
        return name
    key = lambda s: re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()
    n = key(name)
    ra = difflib.SequenceMatcher(None, n, key(team_a)).ratio() if team_a else -1
    rb = difflib.SequenceMatcher(None, n, key(team_b)).ratio() if team_b else -1
    return team_a if ra >= rb else team_b


def _is_num(x):
    return bool(re.fullmatch(r"\d+(\.\d+)?", x))


def _parse_batting(line, team):
    t = line.split()
    if len(t) < 6:
        return None
    tail = t[-5:]
    if not all(_is_num(x) for x in tail):
        return None
    player, how_out, bowler, fielder = _parse_dismissal(" ".join(t[:-5]))
    if not player:
        return None
    return {
        "team": team, "player": player, "how_out": how_out,
        "bowler": bowler, "fielder": fielder,
        "runs": int(float(tail[0])), "balls": int(float(tail[1])),
        "fours": int(float(tail[2])), "sixes": int(float(tail[3])), "sr": float(tail[4]),
    }


def _parse_bowling(line, team):
    t = line.split()
    if len(t) < 11:
        return None
    tail = t[-10:]
    if not all(_is_num(x) for x in tail):
        return None
    player = " ".join(t[:-10]).strip()
    if not player:
        return None
    return {
        "team": team, "player": player,
        "overs": float(tail[0]), "maidens": int(float(tail[1])), "runs": int(float(tail[2])),
        "wickets": int(float(tail[3])), "econ": float(tail[4]), "dots": int(float(tail[5])),
        "fours_conceded": int(float(tail[6])), "sixes_conceded": int(float(tail[7])),
        "wides": int(float(tail[8])), "no_balls": int(float(tail[9])),
    }


def parse_stumps_pdf(file_like):
    """file_like: path or a file/bytes buffer. Returns dict(meta, batting, bowling)."""
    text_parts = []
    with pdfplumber.open(file_like) as pdf:
        for page in pdf.pages:
            text_parts.append(page.extract_text(x_tolerance=1.5) or "")
    raw = "\n".join(text_parts)
    lines = [re.sub(r"\s+", " ", l).strip() for l in raw.split("\n")]

    # Teams + scores from the "Match Summary" header lines, e.g. "ZAMAN QHPC 190-6 (25.0)".
    # Two-innings (2-day) matches: "TEAM 210-10 (60.0) & 150-4 (35.0)" on one line, or a second line
    # per team further down the same block — both innings are kept, joined with " & ".
    sc = r"\d+(?:[-/]\d+)?(?:\s?(?:d|dec))?"
    head = re.compile(rf"^(.+?) ({sc}) \((\d+(?:\.\d+)?)\)(?: ?& ?({sc}) \((\d+(?:\.\d+)?)\))?$")
    order, scores = [], {}
    for l in lines:
        m = head.match(l)
        if not m:
            if len(order) == 2:
                break                      # end of the summary block
            continue
        name = m.group(1).strip()
        if name not in scores:
            if len(order) == 2:
                break
            order.append(name)
            scores[name] = []
        scores[name].append(f"{m.group(2)} in {m.group(3)} overs")
        if m.group(4):
            scores[name].append(f"{m.group(4)} in {m.group(5)} overs")
    team_a = order[0] if order else ""
    team_b = order[1] if len(order) > 1 else ""
    score_a, score_b = " & ".join(scores.get(team_a, [])), " & ".join(scores.get(team_b, []))

    # Result: the line mentioning the outcome, trimmed to start at the winning team.
    result = ""
    for l in lines:
        if re.search(r"\b(won by|tied|match drawn|drawn|no result)\b", l, re.I):
            idxs = [l.index(t) for t in (team_a, team_b) if t and t in l]
            result = l[min(idxs):] if idxs else l
            break

    meta = {
        "match_id": _meta_value(lines, "Match ID"),
        "date": _meta_value(lines, "Date & Time"),
        "format": _meta_value(lines, "Match Format"),
        "overs": _meta_value(lines, "Overs"),
        "result": result,
        "toss": _meta_value(lines, "Toss"),
        "team_a": team_a, "team_b": team_b,
        "score_a": score_a, "score_b": score_b,
    }

    batting, bowling = [], []
    mode, batting_team, pos = None, "", 0
    for line in lines:
        if re.search(r" R B 4s 6s SR$", line):
            batting_team = _match_team(re.sub(r" R B 4s 6s SR$", "", line).strip(), team_a, team_b)
            mode = "bat"
            pos = 0  # batting order restarts for each innings
            continue
        if line.startswith("Bowler O M R W Eco"):
            mode = "bowl"
            continue
        if re.match(r"^(Extras|Total|Fall Of Wickets|Over Comparison)", line) or line == "":
            if re.match(r"^(Fall Of Wickets|Over Comparison)", line):
                mode = None
            continue
        if mode == "bat":
            row = _parse_batting(line, batting_team)
            if row:
                pos += 1
                row["pos"] = pos
                batting.append(row)
        elif mode == "bowl":
            bowl_team = team_b if batting_team == team_a else team_a
            row = _parse_bowling(line, bowl_team)
            if row:
                bowling.append(row)

    meta["bat_first"] = batting[0]["team"] if batting else ""   # scorecard order = innings order
    return {"meta": meta, "batting": batting, "bowling": bowling}


# ---------------- Summary screenshot (OCR) ----------------
def _ocr_image(file_like):
    import pytesseract
    from PIL import Image, ImageOps
    img = Image.open(file_like).convert("RGB")
    g = ImageOps.grayscale(img)
    g = ImageOps.invert(g)                       # summary is light text on a dark background
    g = g.resize((g.width * 2, g.height * 2))    # upscale helps OCR
    return pytesseract.image_to_string(g, config="--psm 6")


def parse_summary_image(file_like):
    """Read a STUMPS summary screenshot and return the same structure as parse_stumps_pdf
    (only the top batters/bowlers shown in the summary are captured)."""
    raw = _ocr_image(file_like)
    lines = [re.sub(r"\s+", " ", l).strip() for l in raw.split("\n") if l.strip()]

    match_id = ""
    for l in lines:
        m = re.search(r"#\s*([A-Za-z0-9]{5,})", l)
        if m:
            match_id = m.group(1)
            break

    result = ""
    for l in lines:
        if re.search(r"\b(won by|tied|match drawn|drawn|no result)\b", l, re.I):
            result = re.sub(r"\s*[;:.\-_,]+\s*$", "", l).strip()
            break

    header_re = re.compile(r"^(.+?)\s+Overs\s+([\d.]+)\s+(\d+-\d+)\b", re.I)
    row_re = re.compile(
        r"^(?P<bat>.+?)\s+(?P<runs>\d+)(?P<no>\*?)\s*\((?P<balls>\d+)\)\s+"
        r"(?P<bowl>.+?)\s+(?P<w>\d+)\s*-\s*(?P<r>\d+)\b")

    teams, scores = [], []
    blocks = []          # list of (batting_team_index, [rows])
    cur = None
    for l in lines:
        h = header_re.match(l)
        if h:
            teams.append(h.group(1).strip())
            scores.append(f"{h.group(3)} in {h.group(2)} overs")
            cur = {"team_idx": len(teams) - 1, "rows": []}
            blocks.append(cur)
            continue
        r = row_re.match(l)
        if r and cur is not None:
            cur["rows"].append(r.groupdict())

    team_a = teams[0] if len(teams) > 0 else ""
    team_b = teams[1] if len(teams) > 1 else ""
    score_a = scores[0] if len(scores) > 0 else ""
    score_b = scores[1] if len(scores) > 1 else ""

    if not match_id:                              # no readable id -> stable id from the scoreline
        import hashlib
        key = f"{team_a}{score_a}{team_b}{score_b}{result}".lower()
        match_id = "ss-" + hashlib.md5(key.encode()).hexdigest()[:8]

    batting, bowling = [], []
    for blk in blocks:
        bat_team = teams[blk["team_idx"]] if blk["team_idx"] < len(teams) else ""
        bowl_team = team_b if bat_team == team_a else team_a
        for d in blk["rows"]:
            runs, balls = int(d["runs"]), int(d["balls"])
            batting.append({
                "team": bat_team, "player": d["bat"].strip(),
                "how_out": "not out" if d["no"] else "other", "bowler": "", "fielder": "",
                "runs": runs, "balls": balls, "fours": 0, "sixes": 0,
                "sr": round(runs / balls * 100, 2) if balls else 0,
                "pos": ""})  # summary shows top scorers only, not the batting order
            bowling.append({
                "team": bowl_team, "player": d["bowl"].strip(),
                "overs": 0.0, "maidens": 0, "runs": int(d["r"]), "wickets": int(d["w"]),
                "econ": 0, "dots": 0, "fours_conceded": 0, "sixes_conceded": 0,
                "wides": 0, "no_balls": 0})

    meta = {"match_id": match_id, "date": "", "format": "", "overs": "", "result": result,
            "toss": "", "team_a": team_a, "team_b": team_b, "score_a": score_a, "score_b": score_b,
            "bat_first": ""}
    return {"meta": meta, "batting": batting, "bowling": bowling}

# ---------------- PCB official score sheet (photo / scan), read by Claude ----------------
# Handwritten sheets can't be read reliably by normal OCR, so the picture goes to Claude's
# vision model (needs `anthropic_api_key` in the app's Secrets). Whatever it reads is shown
# in editable tables for checking before anything is saved.
PCB_MODEL = "claude-sonnet-5-6"
PCB_FORMAT = "PCB Official Club Cricket Match"
PCB_HOW_OUT = ["caught", "caught & bowled", "bowled", "lbw", "run out", "stumped", "hit wicket",
               "retired hurt", "not out", "did not bat"]

_PCB_BAT = {"type": "object", "properties": {
    "name": {"type": "string", "description": "Batter's full name as written (first + last name columns)"},
    "how_out": {"type": "string", "enum": PCB_HOW_OUT},
    "fielder": {"type": "string", "description": "Catcher / stumper / run-out fielder as written, else empty"},
    "bowler": {"type": "string", "description": "Bowler credited as written (after 'B:'), else empty"},
    "runs": {"type": ["integer", "null"]}, "balls": {"type": ["integer", "null"]},
    "fours": {"type": ["integer", "null"]}, "sixes": {"type": ["integer", "null"]}},
    "required": ["name", "how_out", "fielder", "bowler", "runs", "balls", "fours", "sixes"]}
_PCB_BOWL = {"type": "object", "properties": {
    "name": {"type": "string"}, "type": {"type": "string", "description": "Type column as written, e.g. RmF, OB, SLA"},
    "overs": {"type": "number", "description": "e.g. 7 or 3.4"},
    "maidens": {"type": "integer"}, "runs": {"type": "integer"}, "wickets": {"type": "integer"},
    "wides": {"type": "integer"}, "no_balls": {"type": "integer"}},
    "required": ["name", "type", "overs", "maidens", "runs", "wickets", "wides", "no_balls"]}
PCB_SCHEMA = {"type": "object", "properties": {
    "competition": {"type": "string"},
    "team_a": {"type": "string", "description": "Team written first (left of 'VS')"},
    "team_b": {"type": "string", "description": "Team written second (right of 'VS')"},
    "date": {"type": "string", "description": "Match date as YYYY-MM-DD"},
    "venue": {"type": "string"},
    "overs_per_side": {"type": ["integer", "null"]},
    "winner": {"type": "string", "enum": ["A", "B", "tie", "draw", "no result", "unknown"]},
    "margin": {"type": "string", "description": "e.g. '11 runs' or '3 wickets'; empty if none"},
    "toss_winner": {"type": "string", "enum": ["A", "B", "unknown"]},
    "man_of_the_match": {"type": "string"},
    "innings": {"type": "array", "items": {"type": "object", "properties": {
        "batting_team": {"type": "string", "enum": ["A", "B"]},
        "total": {"type": ["integer", "null"]}, "wickets": {"type": ["integer", "null"]},
        "overs": {"type": ["number", "null"]}, "extras": {"type": ["integer", "null"]},
        "batting": {"type": "array", "items": _PCB_BAT},
        "bowling": {"type": "array", "items": _PCB_BOWL,
                    "description": "The bowling figures listed under this innings (the other team's bowlers)"}},
        "required": ["batting_team", "total", "wickets", "overs", "extras", "batting", "bowling"]}},
    "unclear": {"type": "array", "items": {"type": "string"},
                "description": "Cells you could not read with confidence, e.g. 'Innings 2, Asif Ali balls'"}},
    "required": ["team_a", "team_b", "date", "venue", "overs_per_side", "winner", "margin", "toss_winner",
                 "innings", "unclear"]}

PCB_PROMPT = """This is a Pakistan Cricket Board (PCB) official club cricket score sheet, filled in by hand.
Read it carefully and record it with the record_scoresheet tool. Rules:
- team_a is the team written before "VS", team_b the one after. Use A/B for batting_team, winner and toss_winner.
- Each "Team:" block is one innings: its batters, then Extras and Total. The bowling table straight after it
  (headed with the OTHER team's name) lists the bowlers who bowled at that innings.
- Batter names: join the first-name and last-name columns ("MOHID" + "RIAZ" -> "MOHID RIAZ").
- Dismissal column: "C. X B: Y" or "CT X B: Y" = caught (fielder X, bowler Y); "CB. X B: Y" = caught behind (caught, fielder X);
  "C&B Y" = caught & bowled; "ST. X B: Y" = stumped; "LBW B: Y" = lbw; "B: Y" alone = bowled;
  "RUN OUT (X)" = run out, fielder X; "NOT OUT"; "DID NOT BAT" (runs/balls/fours/sixes null); "RETD HURT" = retired hurt.
- Numbers: "07" = 7, "00" = 0, "-" or "." or blank = 0. Do not use the Mnts (minutes) column.
- Bowling columns are Type (e.g. RmF, LmF, OB, SLA, LB), O, M, R, W, NB, WB. Wides (WB) and no-balls (NB) are counts; ignore small tick marks such as a
  "1/" written before a number. Overs may be like 3.4.
- Copy names as written (keep the spelling). Do not invent players or numbers.
- Check your reading: batting runs + extras should equal the total, the bowlers' overs should add up to the innings overs,
  and the bowlers' wickets should not exceed the wickets that fell. Re-read any cell that breaks these checks.
- List every cell you are unsure about in "unclear"."""


def pcb_image(raw, filename=""):
    """The sheet as a JPEG (bytes) ready to send: EXIF-rotated, first page of a PDF scan, long edge ≤ 2576 px."""
    import io
    from PIL import Image, ImageOps
    if str(filename).lower().endswith(".pdf") or raw[:5] == b"%PDF-":
        with pdfplumber.open(io.BytesIO(raw)) as pdf:
            img = pdf.pages[0].to_image(resolution=220).original
    else:
        img = Image.open(io.BytesIO(raw))
        img = ImageOps.exif_transpose(img)
    img = img.convert("RGB")
    img.thumbnail((2576, 2576))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=90)
    return out.getvalue()


def read_pcb_sheet(raw, filename, api_key, model=None, client=None):
    """Send the sheet to Claude and return (sheet dict in PCB_SCHEMA's shape, usage dict)."""
    import base64
    if client is None:
        import anthropic
        client = anthropic.Anthropic(api_key=api_key)
    jpg = pcb_image(raw, filename)
    msg = client.messages.create(
        model=model or PCB_MODEL, max_tokens=8000,
        tools=[{"name": "record_scoresheet", "description": "Record everything read from the score sheet.",
                "input_schema": PCB_SCHEMA}],
        tool_choice={"type": "tool", "name": "record_scoresheet"},
        messages=[{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                         "data": base64.b64encode(jpg).decode()}},
            {"type": "text", "text": PCB_PROMPT}]}])
    for block in msg.content:
        if getattr(block, "type", "") == "tool_use":
            usage = getattr(msg, "usage", None)
            return dict(block.input), {"input": getattr(usage, "input_tokens", 0),
                                       "output": getattr(usage, "output_tokens", 0)}
    raise ValueError("The sheet couldn't be read — try a clearer photo, or type it in.")


def blank_pcb_sheet():
    bat = [{"name": "", "how_out": "not out", "fielder": "", "bowler": "", "runs": None, "balls": None,
            "fours": None, "sixes": None} for _ in range(11)]
    bowl = [{"name": "", "type": "", "overs": 0.0, "maidens": 0, "runs": 0, "wickets": 0, "wides": 0, "no_balls": 0}
            for _ in range(6)]
    return {"competition": "", "team_a": "", "team_b": "", "date": "", "venue": "", "overs_per_side": None,
            "winner": "unknown", "margin": "", "toss_winner": "unknown", "man_of_the_match": "",
            "innings": [{"batting_team": s, "total": None, "wickets": None, "overs": None, "extras": None,
                         "batting": [dict(r) for r in bat], "bowling": [dict(r) for r in bowl]} for s in "AB"],
            "unclear": []}


# ---- No API key: read the sheet in a Claude chat, paste the reply into the app ----
PCB_CHAT_PROMPT = """Read the attached photo: a Pakistan Cricket Board (PCB) official club cricket score sheet, filled in by hand.
It goes into my cricket stats app, so reply with ONE json code block in exactly the shape below and nothing else.
Use null for a number you cannot read at all.

{"competition": "", "team_a": "", "team_b": "", "date": "YYYY-MM-DD", "venue": "", "overs_per_side": 35,
 "winner": "A or B or tie or draw or no result or unknown", "margin": "e.g. 11 runs or 3 wickets",
 "toss_winner": "A or B or unknown", "man_of_the_match": "",
 "innings": [{"batting_team": "A", "total": 0, "wickets": 0, "overs": 35.0, "extras": 0,
   "batting": [{"name": "", "how_out": "caught", "fielder": "", "bowler": "", "runs": 0, "balls": 0, "fours": 0, "sixes": 0}],
   "bowling": [{"name": "", "type": "RmF", "overs": 0.0, "maidens": 0, "runs": 0, "wickets": 0, "wides": 0, "no_balls": 0}]}],
 "unclear": ["cells you could not read with confidence, e.g. Innings 2, Asif Ali balls"]}

how_out is one of: """ + ", ".join(PCB_HOW_OUT) + """.
Rules:
""" + PCB_PROMPT.split("Rules:\n", 1)[1]

_HOW_OUT_ALIASES = {
    "c": "caught", "ct": "caught", "catch": "caught", "caught behind": "caught", "cb": "caught",
    "c&b": "caught & bowled", "c & b": "caught & bowled", "caught and bowled": "caught & bowled",
    "b": "bowled", "lbw b": "lbw", "leg before": "lbw", "ro": "run out", "runout": "run out",
    "st": "stumped", "hw": "hit wicket", "retd hurt": "retired hurt", "retired": "retired hurt",
    "retired out": "retired hurt", "no": "not out", "notout": "not out", "dnb": "did not bat",
    "did not bat": "did not bat", "yet to bat": "did not bat"}


def _pick_ab(v, sheet, extra):
    """'A'/'B' from a letter or a team name; otherwise one of `extra` (lower-case) or 'unknown'."""
    t = str(v or "").strip()
    if t.upper() in ("A", "B"):
        return t.upper()
    if t.lower() in extra:
        return t.lower()
    for side in "AB":
        name = str(sheet.get("team_" + side.lower()) or "").strip().lower()
        if name and t.lower() and (t.lower() in name or name in t.lower()):
            return side
    return "unknown"


def parse_pasted_sheet(text):
    """The reply Claude gave in a chat (JSON, maybe inside ``` fences or with words around it) -> a sheet
    dict in PCB_SCHEMA's shape. Raises ValueError with a plain message if it can't be used."""
    import json
    s = str(text or "").strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", s, re.S)
    if m:
        s = m.group(1)
    i, j = s.find("{"), s.rfind("}")
    if i < 0 or j <= i:
        raise ValueError("No score sheet found in the pasted text — copy Claude's whole reply.")
    try:
        d = json.loads(s[i:j + 1])
    except json.JSONDecodeError:
        try:   # trailing commas are the usual slip
            d = json.loads(re.sub(r",\s*([}\]])", r"\1", s[i:j + 1]))
        except json.JSONDecodeError:
            raise ValueError("The pasted text looks cut off or changed — copy Claude's whole reply again "
                             "(use the copy button on its code block).")
    if not isinstance(d, dict) or not isinstance(d.get("innings"), list) or not d["innings"]:
        raise ValueError("That doesn't look like a score sheet — it has no innings.")
    out = blank_pcb_sheet()
    for key in ("competition", "team_a", "team_b", "date", "venue", "margin", "man_of_the_match"):
        if d.get(key) is not None:
            out[key] = str(d[key]).strip()
    ovs = d.get("overs_per_side")
    out["overs_per_side"] = _num(ovs) or None if ovs not in (None, "") else None
    out["winner"] = _pick_ab(d.get("winner"), out, ("tie", "draw", "no result"))
    out["toss_winner"] = _pick_ab(d.get("toss_winner"), out, ())
    unclear = [str(x) for x in (d.get("unclear") or []) if str(x).strip()]

    def opt(v, cast=int):      # None stays None (unread), otherwise a number
        return None if v is None or str(v).strip() == "" else _num(v, cast)

    inns = []
    for n, inn in enumerate([x for x in d["innings"] if isinstance(x, dict)][:2], 1):
        side = _pick_ab(inn.get("batting_team"), out, ())
        if side == "unknown":
            side = "AB"[n - 1]
        bat = []
        for r in inn.get("batting") or []:
            if not isinstance(r, dict) or not str(r.get("name") or "").strip():
                continue
            how = re.sub(r"\s+", " ", str(r.get("how_out") or "").strip().lower().replace(".", ""))
            how = how if how in PCB_HOW_OUT else _HOW_OUT_ALIASES.get(how, how)
            if how not in PCB_HOW_OUT:
                unclear.append(f"Innings {n}, {r.get('name')}: how out written as '{r.get('how_out')}'")
                how = "caught" if str(r.get("fielder") or "").strip() else ("bowled" if r.get("bowler") else "not out")
            dnb = how == "did not bat"
            bat.append({"name": str(r["name"]).strip(), "how_out": how,
                        "fielder": str(r.get("fielder") or "").strip(), "bowler": str(r.get("bowler") or "").strip(),
                        **{c: (None if dnb else opt(r.get(c))) for c in ("runs", "balls", "fours", "sixes")}})
        bowl = []
        for r in inn.get("bowling") or []:
            if not isinstance(r, dict) or not str(r.get("name") or "").strip():
                continue
            bowl.append({"name": str(r["name"]).strip(), "type": str(r.get("type") or "").strip(),
                         "overs": _num(r.get("overs"), float),
                         **{c: _num(r.get(c)) for c in ("maidens", "runs", "wickets", "wides", "no_balls")}})
        inns.append({"batting_team": side, "total": opt(inn.get("total")), "wickets": opt(inn.get("wickets")),
                     "overs": opt(inn.get("overs"), float), "extras": opt(inn.get("extras")),
                     "batting": bat, "bowling": bowl})
    if len(inns) == 1:     # one innings only (rain, abandoned): keep the other side's blank innings
        other = "B" if inns[0]["batting_team"] == "A" else "A"
        inns.append(next(x for x in out["innings"] if x["batting_team"] == other))
    out["innings"] = inns
    out["unclear"] = unclear
    return out


def pcb_type(t):
    """Sheet bowling type -> 'Pace' / 'Spin' (None if blank or unknown): RmF, LmF, RM -> Pace; OB, SLA, LB -> Spin."""
    t = re.sub(r"[^A-Z]", "", str(t or "").upper())
    if not t:
        return None
    if re.search(r"(OB|OS|LB|LBG|SLA|SLC|SLO|LS|OFF|LEG|SPIN|CHINAMAN|WRIST)", t):
        return "Spin"
    if re.search(r"(F|M|FAST|MED|PACE|SEAM|SWING)$", t) or t in ("RM", "LM", "RF", "LF"):
        return "Pace"
    return None


def _nice_name(name):
    """'MOHID  RIAZ' -> 'Mohid Riaz' (only when written all in capitals)."""
    n = " ".join(str(name or "").replace("\u00a0", " ").split()).strip(" .,-")
    return n.title() if n.isupper() else n


def _num(v, cast=int):
    try:
        if v is None or (isinstance(v, float) and v != v) or str(v).strip() in ("", "-", "."):
            return cast(0)
        return cast(float(str(v).strip()))
    except (TypeError, ValueError):
        return cast(0)


def _full_from_xi(short, xi):
    """A fielder/bowler written short on the sheet ('SADDIQ') -> the full name from that team's XI
    ('Mohammed Saddiq') when exactly one player fits; otherwise as written."""
    toks = [t for t in re.split(r"[\s.]+", str(short or "").lower()) if t]
    if not toks:
        return ""
    fits = [p for p in xi if all(any(w == t or (len(t) == 1 and w.startswith(t)) for w in p.lower().split())
                                 for t in toks)]
    return fits[0] if len(set(fits)) == 1 else _nice_name(short)


def pcb_to_parsed(sheet):
    """A checked score sheet -> the same structure as parse_stumps_pdf, so it saves like any upload."""
    import hashlib
    ta = " ".join(str(sheet.get("team_a") or "").split()).upper() or "TEAM A"
    tb = " ".join(str(sheet.get("team_b") or "").split()).upper() or "TEAM B"
    name_of = {"A": ta, "B": tb}
    other = {"A": "B", "B": "A"}
    inns = [i for i in sheet.get("innings") or [] if i.get("batting_team") in ("A", "B")]
    xi = {"A": [], "B": []}                       # each team's players, to complete short names
    for i in inns:
        xi[i["batting_team"]] += [_nice_name(b.get("name")) for b in i.get("batting") or [] if str(b.get("name") or "").strip()]
        xi[other[i["batting_team"]]] += [_nice_name(b.get("name")) for b in i.get("bowling") or []
                                          if str(b.get("name") or "").strip()]
    batting, bowling, scores = [], [], {"A": [], "B": []}
    for i in inns:
        side, opp = i["batting_team"], other[i["batting_team"]]
        pos = 0
        for b in i.get("batting") or []:
            nm = _nice_name(b.get("name"))
            how = str(b.get("how_out") or "").strip().lower()
            if not nm or how == "did not bat":
                continue
            how = {"hit wicket": "other", "retired hurt": "not out", "": "other"}.get(how, how)
            if how not in ("caught", "caught & bowled", "bowled", "lbw", "run out", "stumped", "not out", "other"):
                how = "other"
            runs, balls = _num(b.get("runs")), _num(b.get("balls"))
            fielder = b.get("fielder") or ""
            if how == "caught & bowled" and not str(fielder).strip():
                fielder = b.get("bowler") or ""
            pos += 1
            batting.append({"team": name_of[side], "player": nm, "how_out": how,
                            "bowler": _full_from_xi(b.get("bowler"), xi[opp]),
                            "fielder": _full_from_xi(fielder, xi[opp]) if how in
                            ("caught", "caught & bowled", "stumped", "run out") else "",
                            "runs": runs, "balls": balls, "fours": _num(b.get("fours")), "sixes": _num(b.get("sixes")),
                            "sr": round(runs / balls * 100, 2) if balls else 0, "pos": pos})
        for w in i.get("bowling") or []:
            nm = _nice_name(w.get("name"))
            if not nm:
                continue
            overs, runs = _num(w.get("overs"), float), _num(w.get("runs"))
            balls = int(overs) * 6 + int(round((overs - int(overs)) * 10))
            bowling.append({"team": name_of[opp], "player": nm, "overs": overs, "maidens": _num(w.get("maidens")),
                            "runs": runs, "wickets": _num(w.get("wickets")),
                            "econ": round(runs / (balls / 6), 2) if balls else 0, "dots": 0,
                            "fours_conceded": 0, "sixes_conceded": 0,
                            "wides": _num(w.get("wides")), "no_balls": _num(w.get("no_balls")),
                            "sheet_type": pcb_type(w.get("type"))})
        if i.get("total") is not None:
            ov = i.get("overs")
            ov_txt = f"{float(ov):.1f}" if ov not in (None, "") else ""
            scores[side].append(f"{_num(i.get('total'))}-{_num(i.get('wickets'))}" + (f" in {ov_txt} overs" if ov_txt else ""))
    win, margin = sheet.get("winner"), " ".join(str(sheet.get("margin") or "").split())
    result = ({"A": f"{ta} won", "B": f"{tb} won"}.get(win, "") + (f" by {margin}" if margin and win in ("A", "B") else "")
              or {"tie": "Match tied", "draw": "Match drawn", "no result": "No result"}.get(win, ""))
    toss = {"A": f"{ta} won the toss", "B": f"{tb} won the toss"}.get(sheet.get("toss_winner"), "")
    date = str(sheet.get("date") or "").strip()[:10]
    key = f"{date}|{ta}|{tb}|{'&'.join(scores['A'])}|{'&'.join(scores['B'])}".lower()
    meta = {"match_id": "pcb-" + hashlib.md5(key.encode()).hexdigest()[:10], "date": date,
            "format": PCB_FORMAT, "overs": str(sheet.get("overs_per_side") or ""), "result": result, "toss": toss,
            "team_a": ta, "team_b": tb, "score_a": " & ".join(scores["A"]), "score_b": " & ".join(scores["B"]),
            "venue_text": " ".join(str(sheet.get("venue") or "").split()),
            "man_of_the_match": _nice_name(sheet.get("man_of_the_match")),
            "bat_first": name_of[inns[0]["batting_team"]] if inns else ""}
    return {"meta": meta, "batting": batting, "bowling": bowling}


def pcb_checks(sheet):
    """Quick arithmetic checks to show next to the tables: [(ok, message)]."""
    names = {"A": sheet.get("team_a") or "Team A", "B": sheet.get("team_b") or "Team B"}
    out = []
    for n, i in enumerate(sheet.get("innings") or [], 1):
        team = names.get(i.get("batting_team"), "?")
        bats = [b for b in i.get("batting") or [] if str(b.get("name") or "").strip()]
        bowls = [w for w in i.get("bowling") or [] if str(w.get("name") or "").strip()]
        total, extras = i.get("total"), i.get("extras")
        runs = sum(_num(b.get("runs")) for b in bats)
        if total is not None:
            got = runs + _num(extras)
            out.append((got == _num(total), f"Innings {n} ({team}): batters {runs} + extras {_num(extras)} = {got}"
                        f" — total on sheet {_num(total)}"))
        outs = sum(1 for b in bats if str(b.get("how_out")) not in ("not out", "did not bat", "retired hurt"))
        if i.get("wickets") is not None:
            out.append((outs == _num(i.get("wickets")),
                        f"Innings {n}: {outs} batters out — sheet says {_num(i.get('wickets'))} wickets"))
        bw = sum(_num(w.get("wickets")) for w in bowls)
        run_outs = sum(1 for b in bats if b.get("how_out") == "run out")
        out.append((bw + run_outs <= outs or not bats,
                    f"Innings {n}: bowlers' wickets {bw}" + (f" + {run_outs} run out(s)" if run_outs else "")
                    + f" vs {outs} batters out"))
        balls = sum(int(_num(w.get("overs"), float)) * 6 + int(round((_num(w.get("overs"), float) % 1) * 10)) for w in bowls)
        if i.get("overs") not in (None, "") and bowls:
            want = int(_num(i.get("overs"), float)) * 6 + int(round((_num(i.get("overs"), float) % 1) * 10))
            out.append((balls == want, f"Innings {n}: bowlers' overs {balls // 6}.{balls % 6} — innings overs "
                        f"{want // 6}.{want % 6}"))
    return out
