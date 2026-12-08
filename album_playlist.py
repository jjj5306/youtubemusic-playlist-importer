"""Put every release of one or more artists into one YouTube Music playlist.

Usage:
    python album_playlist.py --setup                      # first login (headers from F12)
    python album_playlist.py "Green Day" "Green Day"        # one artist
    python album_playlist.py "인디밴드" 혁오 잔나비 새소년    # artists in 가나다 order
    python album_playlist.py "인디밴드" -f artists.txt      # artists from a file
    python album_playlist.py "인디밴드" -f artists.txt --input-order --dry-run
"""
import argparse
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ytmusicapi import YTMusic

CONFIG_FILE = Path(__file__).with_name("config.json")

# Headers a browser sends that break ytmusicapi's requests: the browser
# compresses its request body (ytmusicapi does not), and HTTP/2 pseudo-headers
# such as ":authority" are not real headers.
DROP_HEADERS = {"content-encoding", "accept-encoding", "content-length", "host"}

# Instrumental versions: "Inst.", "(Inst)", "Instrumental", "MR", "반주"
INST_RE = re.compile(r"\binst(\.|rumental)?\b|반주", re.IGNORECASE)
# Standalone "MR" only: case-sensitive so "Mr." survives, and not glued to
# "." or letters so titles like "MR.MILES" survive.
MR_RE = re.compile(r"(?<![\w.])MR(?![\w.])")


def is_inst(title: str) -> bool:
    return bool(INST_RE.search(title) or MR_RE.search(title))


# ---------------------------------------------------------------- login setup

def read_clipboard() -> str:
    try:
        import tkinter
        root = tkinter.Tk()
        root.withdraw()
        text = root.clipboard_get()
        root.destroy()
        return text
    except Exception:
        return ""


def parse_headers(raw: str) -> dict:
    """Accept both copy formats of Chrome/Firefox DevTools:
    "name: value" per line, or name and value on alternating lines."""
    lines = [l.strip() for l in raw.splitlines() if l.strip()]
    pair_re = re.compile(r"^(:?[A-Za-z0-9-]+):\s?(.*)$")
    if sum(bool(pair_re.match(l)) for l in lines) >= len(lines) * 0.6:
        pairs = [pair_re.match(l).groups() for l in lines if pair_re.match(l)]
    else:
        pairs = [(lines[i].rstrip(":"), lines[i + 1]) for i in range(0, len(lines) - 1, 2)]
    headers = {}
    for name, value in pairs:
        name = name.lower()
        if name.startswith(":") or name in DROP_HEADERS:
            continue
        headers[name] = value
    headers.setdefault("x-goog-authuser", "0")
    return headers


def setup() -> None:
    print("music.youtube.com 에서 F12 → Network → 'browse' 요청(POST)의 Request Headers를 복사해 두세요.")
    raw = read_clipboard()
    if "cookie" in raw.lower() and input("클립보드에 복사된 헤더를 사용할까요? [Y/n]: ").strip().lower() in ("", "y"):
        pass
    else:
        print("헤더를 붙여 넣은 뒤, 빈 줄에서 Enter를 한 번 더 누르세요.")
        lines = []
        while (line := input()).strip():
            lines.append(line)
        raw = "\n".join(lines)
    headers = parse_headers(raw)
    if "cookie" not in headers:
        sys.exit("cookie 헤더가 없습니다. music.youtube.com 의 browse 요청 헤더를 복사했는지 확인하세요.")
    try:
        YTMusic(headers).get_library_playlists(limit=1)
    except Exception as e:
        sys.exit(f"로그인 확인에 실패했습니다: {e}")
    CONFIG_FILE.write_text(json.dumps({"auth": headers}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"로그인 확인 완료. {CONFIG_FILE.name} 파일을 만들었습니다.")


# ---------------------------------------------------------------- artists

SPEC_RE = re.compile(r"^(?P<name>[^=\[]+?)\s*(?:=\s*(?P<queries>[^\[]+?))?\s*(?:\[(?P<only>[^\]]*)\])?\s*$")


def parse_spec(line: str) -> dict:
    """`이름`, `이름 = 검색어 + 검색어`, `이름 [앨범1, 앨범2]` (see README)."""
    m = SPEC_RE.match(line.strip())
    if not m:
        sys.exit(f"아티스트 표기를 읽을 수 없습니다: {line}")
    name = m["name"].strip()
    queries = [q.strip() for q in (m["queries"] or name).split("+") if q.strip()]
    only = [o.strip() for o in (m["only"] or "").split(",") if o.strip()]
    return {"name": name, "queries": queries, "only": only, "exclude": []}


def read_artist_file(path: str) -> list[dict]:
    """One artist per line; `#` lines are comments. A `- ` line under an
    artist excludes a release (`- 제목`) or one song (`- 제목 > 곡`)."""
    specs = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("- "):
            if not specs:
                sys.exit(f"제외 줄 위에 아티스트가 없습니다: {line}")
            release, _, track = line[2:].partition(" > ")
            specs[-1]["exclude"].append({"release": release.strip(), "track": track.strip(), "line": line})
        else:
            specs.append(parse_spec(line))
    return specs


def title_matcher(pattern: str, titles: list[str]):
    """Match titles against a pattern from the artist list. An exact title
    (ignoring case) wins; otherwise a part of the title is enough. So `1`
    hits only the release named "1" when there is one."""
    pattern = pattern.casefold()
    if any(t.casefold() == pattern for t in titles):
        return lambda text: text.casefold() == pattern
    return lambda text: pattern in text.casefold()


def apply_excludes(spec: dict, releases: list[dict]) -> list[dict]:
    """Drop excluded releases and songs after duplicates are worked out, so a
    song left out with its album does not come back from a pre-release single.
    Returns the releases left."""
    rel_hit = {e["line"]: title_matcher(e["release"], [r["title"] for r in releases]) for e in spec["exclude"]}
    used = set()
    left = []
    for r in releases:
        r["excluded"] = []
        rules = [e for e in spec["exclude"] if rel_hit[e["line"]](r["title"])]
        if any(not e["track"] for e in rules):
            used |= {e["line"] for e in rules if not e["track"]}
            continue
        trk_hit = {e["line"]: title_matcher(e["track"], [t["title"] for t in r["tracks"]]) for e in rules}
        for t in r["tracks"]:
            match = [e for e in rules if trk_hit[e["line"]](t["title"])]
            used |= {e["line"] for e in match}
            if match and t in r["kept"]:
                r["excluded"].append(t)
        r["kept"] = [t for t in r["kept"] if t not in r["excluded"]]
        left.append(r)
    for e in spec["exclude"]:
        if e["line"] not in used:
            print(f"경고: {spec['name']}의 제외 항목에 맞는 발매작·곡이 없습니다: {e['line']}")
    return left


def name_key(name: str):
    """가나다 order: Hangul names first, then Latin names, then the rest."""
    c = name[0]
    group = 0 if ("가" <= c <= "힣" or "ㄱ" <= c <= "ㅣ") else 1 if c.isascii() and c.isalpha() else 2
    return group, name.casefold()


def find_artist(yt: YTMusic, query: str) -> dict:
    """Top search hit. Not an exact-name match: small channels that share a
    Korean name (e.g. "김승주") would win over the real artist. When the top
    hit is wrong, write `이름 = 다른 검색어` in the artist list."""
    results = [r for r in yt.search(query, filter="artists") if r.get("browseId")]
    if not results:
        sys.exit(f"아티스트를 찾지 못했습니다: {query}")
    return results[0]


def collect_releases(yt: YTMusic, artist_id: str, include_singles: bool) -> list[dict]:
    artist = yt.get_artist(artist_id)
    releases = []
    for key in ("albums", "singles"):
        section = artist.get(key) or {}
        items = section.get("results", [])
        if section.get("params"):  # "more" page holds the full list
            items = yt.get_artist_albums(section["browseId"], section["params"], limit=None)
        for pos, item in enumerate(items):
            kind = "Album" if key == "albums" else (item.get("type") or "Single")
            if kind == "Single" and not include_singles:
                continue
            releases.append({
                "title": item["title"],
                "browseId": item["browseId"],
                "year": int(item["year"]) if str(item.get("year", "")).isdigit() else 9999,
                "kind": kind,
                # artist page lists newest first, so a bigger position is older
                "pos": -pos,
                "src": f"{artist_id}:{key}",  # pos is comparable only within one list
            })
    return releases


def release_date(yt: YTMusic, rel: dict) -> str:
    """Month-day of the first track's publish date, used to order releases of
    the same year. YouTube only gives a year for albums. Old catalogs were
    often uploaded years later, so the date is trusted only when its year
    matches the album year."""
    if not rel["tracks"]:
        return ""
    try:
        mf = yt.get_song(rel["tracks"][0]["videoId"])["microformat"]["microformatDataRenderer"]
        date = mf.get("publishDate", "")[:10]
    except Exception:
        return ""
    return date if date[:4] == str(rel["year"]) else ""


def sort_releases(yt: YTMusic, releases: list[dict]) -> list[dict]:
    years = [r["year"] for r in releases]
    for r in releases:
        r["date"] = release_date(yt, r) if years.count(r["year"]) > 1 else ""
    # A release without a trusted date borrows the date of the release just
    # before it in the same list and year, so it stays right after that one
    # instead of jumping to the start of the year.
    by_list = {}
    for r in sorted(releases, key=lambda r: r["pos"]):
        by_list.setdefault((r["src"], r["year"]), []).append(r)
    for group in by_list.values():
        last = ""
        for r in group:
            last = r["date"] or last
            r["sort_date"] = last
    # Oldest first. Same year: date, a real date before a borrowed one, then
    # page order. Same day (original and deluxe out together): fewer tracks
    # first, so the original counts as the earlier release.
    return sorted(releases, key=lambda r: (
        r["year"], r["sort_date"], not r["date"],
        len(r["tracks"]) if r["date"] else 0, r["pos"]))


def _walk(node):
    if isinstance(node, dict):
        if "musicResponsiveListItemRenderer" in node:
            yield node["musicResponsiveListItemRenderer"]
        for v in node.values():
            yield from _walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from _walk(v)


def album_tracks(yt: YTMusic, browse_id: str) -> list[dict]:
    """Read tracks straight from the raw response.

    ytmusicapi's parser drops videoId when a track is greyed out (e.g. when
    not logged in), so we read playlistItemData ourselves.
    """
    raw = yt._send_request("browse", {"browseId": browse_id})
    tracks, seen = [], set()
    for r in _walk(raw):
        vid = (r.get("playlistItemData") or {}).get("videoId")
        if not vid or vid in seen:
            continue
        runs = (r["flexColumns"][0]["musicResponsiveListItemFlexColumnRenderer"]
                .get("text", {}).get("runs", []))
        title = "".join(x.get("text", "") for x in runs)
        seen.add(vid)
        tracks.append({"videoId": vid, "title": title})
    return tracks


FEAT_RE = re.compile(r"[\(\[](feat|ft|prod|with)\b[^\)\]]*[\)\]]", re.IGNORECASE)
KIND_RANK = {"Album": 0, "EP": 1, "Single": 2}


def song_key(title: str) -> str:
    """Same song on different releases gets a different videoId, so compare
    titles: ignore case, spacing, punctuation and (feat./prod.) credits.
    Markers such as (Live) or (Remix) stay, so those versions are kept."""
    return re.sub(r"[\W_]+", "", FEAT_RE.sub("", title).lower())


LIVE_RE = re.compile(r"\blive\b|라이브", re.IGNORECASE)


def filter_tracks(releases: list[dict]) -> None:
    """Set rel["kept"], rel["inst"] and rel["dups"] on releases sorted oldest first.

    A song on several releases is kept once:
    1. a release made only of songs from earlier releases (compilation,
       repackage) is dropped whole;
    2. a single/EP whose songs all reappear on one later release
       (pre-release) is dropped whole;
    3. other overlaps keep the album copy over the EP, the EP over the single,
       and among the same kind the earlier, original release.
    Live albums are recorded anew, so their songs never count as duplicates."""
    for r in releases:
        r["inst"] = [t for t in r["tracks"] if is_inst(t["title"])]
        r["kept"] = [t for t in r["tracks"] if not is_inst(t["title"])]
        r["dups"] = []
        live = "live:" if LIVE_RE.search(r["title"]) else ""
        r["_key"] = lambda t, live=live: live + song_key(t["title"])

    def keys(r):
        return {r["_key"](t) for t in r["kept"]}

    def drop(r):
        r["dups"] += r["kept"]
        r["kept"] = []

    seen = set()
    for r in releases:  # 1
        if r["kept"] and keys(r) <= seen:
            drop(r)
        seen |= keys(r)
    for i, r in enumerate(releases):  # 2
        if r["kind"] != "Album" and r["kept"] and any(keys(r) <= keys(later) for later in releases[i + 1:] if later["kept"]):
            drop(r)
    order = sorted(range(len(releases)), key=lambda i: (KIND_RANK.get(releases[i]["kind"], 2), i))
    seen = set()
    for i in order:  # 3
        r = releases[i]
        keep = []
        for t in r["kept"]:
            (r["dups"] if r["_key"](t) in seen else keep).append(t)
        seen |= {r["_key"](t) for t in keep}
        r["kept"] = keep
    for r in releases:
        del r["_key"]


# ---------------------------------------------------------------- planning

def plan_artist(auth, spec: dict, include_singles: bool) -> dict:
    yt = YTMusic(auth) if auth else YTMusic()  # one client per thread
    found = [find_artist(yt, q) for q in spec["queries"]]
    releases = []
    for a in found:
        releases += collect_releases(yt, a["browseId"], include_singles)
    if spec["only"]:
        titles = [r["title"] for r in releases]
        hits = [title_matcher(o, titles) for o in spec["only"]]
        releases = [r for r in releases if any(hit(r["title"]) for hit in hits)]
    for r in releases:
        r["tracks"] = album_tracks(yt, r["browseId"])
    releases = sort_releases(yt, releases)
    filter_tracks(releases)
    releases = apply_excludes(spec, releases)
    return {**spec, "found": [a["artist"] for a in found], "releases": releases}


def print_plan(plans: list[dict]) -> list[str]:
    video_ids = []
    for p in plans:
        n = sum(len(r["kept"]) for r in p["releases"])
        print(f"\n■ {p['name']} → {' + '.join(p['found'])}  ({n}곡)")
        for r in p["releases"]:
            when = r["date"] or r["year"]
            if r["kept"]:
                print(f"  [{when:<10}] {r['kind']:<6} {r['title']}  ({len(r['kept'])}곡)")
            else:
                print(f"  [{when:<10}] {r['kind']:<6} {r['title']}  (전부 제외)")
            for label, key in (("지정", "excluded"), ("inst", "inst"), ("중복", "dups")):
                for t in r[key]:
                    print(f"      - {label} 제외: {t['title']}")
            video_ids += [t["videoId"] for t in r["kept"]]
    print(f"\n총 {len(plans)}팀, {len(video_ids)}곡")
    return video_ids


# ---------------------------------------------------------------- playlist

def fill_playlist(yt: YTMusic, title: str, video_ids: list[str], privacy: str, assume_yes: bool) -> str:
    """Refill the library playlist named `title` if there is one, else create it."""
    existing = next((p for p in yt.get_library_playlists(limit=None) if p["title"] == title), None)
    if existing:
        pid = existing["playlistId"]
        tracks = yt.get_playlist(pid, limit=None)["tracks"]
        if tracks and not assume_yes and input(
                f"기존 재생목록 '{title}'({len(tracks)}곡)을 비우고 다시 채웁니다. 계속할까요? [y/N]: ").strip().lower() != "y":
            sys.exit("취소했습니다.")
        items = [{"videoId": t["videoId"], "setVideoId": t["setVideoId"]} for t in tracks if t.get("setVideoId")]
        for i in range(0, len(items), 100):
            yt.remove_playlist_items(pid, items[i:i + 100])
    else:
        pid = yt.create_playlist(title, "앨범 발매 순서대로, inst·중복 제외", privacy_status=privacy)
        if not isinstance(pid, str):
            sys.exit(f"플레이리스트 생성 실패: {pid}")
    for i in range(0, len(video_ids), 50):  # big batches get rejected
        for _ in range(3):
            res = yt.add_playlist_items(pid, video_ids[i:i + 50], duplicates=True)
            if isinstance(res, dict) and res.get("status") == "STATUS_SUCCEEDED":
                break
            time.sleep(3)
        else:
            sys.exit(f"{i + 1}번째 곡부터 추가에 실패했습니다: {res}")
        print(f"  {min(i + 50, len(video_ids))}/{len(video_ids)}", flush=True)
    return pid


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("playlist", nargs="?", help="플레이리스트 이름 (같은 이름이 있으면 비우고 다시 채움)")
    ap.add_argument("artists", nargs="*", help="아티스트 이름 (여러 명 가능)")
    ap.add_argument("-f", "--file", help="아티스트 목록 파일 (한 줄에 한 팀)")
    ap.add_argument("--input-order", action="store_true", help="가나다순 대신 입력한 순서대로 배치")
    ap.add_argument("--no-singles", action="store_true", help="싱글은 빼고 정규 앨범과 EP만 넣음")
    ap.add_argument("--dry-run", action="store_true", help="플레이리스트를 건드리지 않고 계획만 출력")
    ap.add_argument("--privacy", default="PRIVATE", choices=["PRIVATE", "UNLISTED", "PUBLIC"],
                    help="새로 만들 때의 공개 범위")
    ap.add_argument("-y", "--yes", action="store_true", help="확인 질문 없이 진행")
    ap.add_argument("--setup", action="store_true", help="로그인 헤더로 config.json 만들기")
    args = ap.parse_args()

    if args.setup or (not CONFIG_FILE.exists() and not args.dry_run):
        if not args.setup:
            print(f"{CONFIG_FILE.name}이 없어서 로그인 설정부터 진행합니다.")
        setup()
        if not args.playlist:
            return
    if not args.playlist:
        ap.error("플레이리스트 이름을 넣으세요.")

    specs = [parse_spec(a) for a in args.artists]
    if args.file:
        specs += read_artist_file(args.file)
    if not specs:
        ap.error("아티스트를 하나 이상 넣으세요.")
    if not args.input_order:
        specs.sort(key=lambda s: name_key(s["name"]))

    auth = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))["auth"] if CONFIG_FILE.exists() else None
    print(f"{len(specs)}팀의 발매 목록을 가져오는 중...")
    with ThreadPoolExecutor(6) as ex:
        plans = list(ex.map(lambda s: plan_artist(auth, s, not args.no_singles), specs))
    video_ids = print_plan(plans)

    if args.dry_run or not video_ids:
        return
    if not args.yes and input(f"'{args.playlist}'에 이 순서로 넣을까요? [y/N]: ").strip().lower() != "y":
        return
    yt = YTMusic(auth)
    pid = fill_playlist(yt, args.playlist, video_ids, args.privacy, args.yes)
    count = len(yt.get_playlist(pid, limit=None)["tracks"])
    print(f"완료 ({count}곡): https://music.youtube.com/playlist?list={pid}")


if __name__ == "__main__":
    main()
