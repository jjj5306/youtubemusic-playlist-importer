# YouTube Music Playlist Importer

English | [한국어](README.ko.md)

Give it some artist names, and it puts every album, EP and single of those artists into one YouTube Music playlist, in release order (and in track order inside each album). You can put many artists into one playlist. Instrumental tracks are skipped, and a song that appears on several releases goes in only once. The exact rules are in [How it works](#how-it-works).

Made for people who listen to albums from start to finish, not on shuffle.

## Example

A playlist built this way from the albums of Korean indie bands. The artist list is in [인디밴드.txt](인디밴드.txt).

- 인디밴드 (Indie bands): https://music.youtube.com/playlist?list=PLFBynJ2fJNy0

## Install

The tool talks to YouTube Music through [ytmusicapi](https://github.com/sigma67/ytmusicapi), an open source library. Install it into a virtual environment `.venv` inside this folder, so it stays apart from your other Python setups.

Skip this if `.venv` already exists. For a first install, or on another computer, run these two commands in this folder:

```powershell
python -m venv .venv
```

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Before running the tool, turn the virtual environment on. After that, every `python` command in this README runs with the environment's Python.

```powershell
.\.venv\Scripts\Activate.ps1
```

On macOS or Linux, use `.venv/bin/pip` and `source .venv/bin/activate` instead.

`requirements.txt` pins ytmusicapi to 1.12.4. The script uses some of the library's internal functions, so when you upgrade it, check that things still work with `--dry-run` first.

## First login

1. Sign in to https://music.youtube.com in your browser and press F12.
2. In the Network tab, type `browse` in the filter box, then click a menu on the left (Explore, Library, …). Just reloading the page does not send the request.
3. Click the `browse?prettyPrint=false` (POST) request that shows up, and copy all of its Request Headers. Selecting them with the mouse and copying works too.
4. Run:

```powershell
python album_playlist.py --setup
```

If the headers are on your clipboard, it asks whether to use them. Otherwise paste the headers into the terminal and press Enter once more on an empty line.

The script cleans up the headers, checks that the login works, and writes `config.json`. Everything after that uses this file. If you run a playlist command without `config.json`, it starts with this step.

- `config.json` holds your account cookies. Do not share it. It is in `.gitignore`.
- If you sign out or the cookies expire, run `--setup` again.

## Usage

```powershell
python album_playlist.py "Green Day - Every Album" "Green Day"
```

```powershell
python album_playlist.py "Punk" "Green Day" "The Offspring" "blink-182"
```

```powershell
python album_playlist.py "Punk" -f artists.txt --dry-run
```

The first argument is the playlist name, followed by the artists. If your library already has a playlist with that name, the tool empties it and fills it again. Otherwise it creates a new one.

| Option | What it does |
|---|---|
| `-f FILE` | Read artists from a file (one per line; lines starting with `#` are ignored; see [Leaving out releases or songs](#leaving-out-releases-or-songs)) |
| `--input-order` | Keep the artists in the order you gave, instead of sorting by name |
| `--no-singles` | Leave out singles; only albums and EPs |
| `--dry-run` | Do not touch any playlist; only print what goes in and what is left out |
| `--privacy` | Visibility of a new playlist: `PRIVATE` (default) / `UNLISTED` / `PUBLIC` |
| `-y` | Do not ask for confirmation |
| `--setup` | Create `config.json` from your login headers |

### Writing artist names

Each name is matched to the top artist in a YouTube Music search. When the search finds the wrong artist, or one band is split over several channels, write it like this:

| Entry | Meaning |
|---|---|
| `Green Day` | The top artist when searching "Green Day" |
| `설 = SURL` | Search for "SURL", but show and sort it as "설" |
| `지소쿠리클럽 = jisokuryClub + JISOKURY` | Merge two channels (e.g. before and after a rename) into one artist |
| `이승윤 [0집, 역성]` | Only releases whose title contains "0집" or "역성" |

### Leaving out releases or songs

In an artist file, lines starting with `- ` right under an artist leave out some of that artist's releases or songs. Use it for soundtracks, collaborations or songs sung by someone else.

```text
Green Day
  - Nimrod > Prosthetic Head
  - Broadway Cast Recording
The Offspring
```

| Entry | Meaning |
|---|---|
| `- Broadway Cast Recording` | Leave out every release whose title contains this text (here `American Idiot - The Original Broadway Cast Recording`) |
| `- Nimrod > Prosthetic Head` | Leave out the song "Prosthetic Head" from the release "Nimrod" |

- Matching ignores case. If a release (or song) has exactly the title you wrote, only that one matches; otherwise a part of the title is enough. So `- 1` leaves out only a release named `1`, not `1 (remake)`. Release names in `[ ]` follow the same rule.
- Releases and songs are left out after duplicates are worked out. So when you leave out an album, its pre-release singles, which were dropped as duplicates of the album, stay out too.
- `--dry-run` marks them as `지정 제외` (excluded by you), and warns about an entry that matches nothing.

### Be careful with names

- **Check the matches with `--dry-run`.** It prints which artist each name was matched to, like `이십사일 → 24th`.
- **Search by the band's real name.** A romanized or translated name easily collides with other artists. For example, searching "이십사일" finds just the one band, while "24th" finds several channels with that name.
- **One band can be credited in several ways.** "HYUKOH", "혁오 HYUKOH" and "HYUKOH & 落日飛車 Sunset Rollercoaster" are all included as long as YouTube Music ties them to the same artist channel. If the channel itself is split (after a rename, for example), merge them with `=` and `+`.

## How it works

### 1. What goes in

- Every **album, EP and single** on the artist's page. Add `--no-singles` to leave singles out.
- Soundtracks and compilations on the artist's page go in too, even if they are mostly other artists' songs. Check with `--dry-run` first, and pick releases with `[ ]` or leave some out with `- ` lines if needed.

### 2. Order

- **Artists:** sorted by name. Korean (Hangul) names come first in 가나다 order, then Latin names in alphabetical order. With `--input-order`, the order you gave is kept.
- **Inside an artist:** oldest release first, and each album keeps its own track order.
- YouTube Music only tells the release year. When an artist has several releases in one year, the upload date of the first track decides the order.
  - If that date is in a different year (an old album uploaded later), it is not trusted, and the release goes right after the one listed before it on the artist page.
  - Releases on the same day: the one with fewer tracks counts as earlier, so an original comes before its deluxe edition.

### 3. No instrumentals

Tracks whose title contains `Inst`, `Inst.`, `Instrumental` or `반주` (Korean for backing track), or a standalone uppercase `MR`, are left out.

| Title | Result |
|---|---|
| `좋은 날 (inst)`, `Dream (Inst.)`, `미아 (Instrumental)` | left out |
| `Good day (MR)`, `좋은 날 [MR]` | left out |
| `MR.MILES`, `Mr. Chu`, `Instinct` | kept |

### 4. Songs on several releases

A song that appears on several releases goes in **only once**, decided in this order:

1. **Compilations and reissues are dropped whole.** That is, an album made only of songs from earlier releases.
   - e.g. ALEPH's `XYZ` collects the songs of the earlier `X`, `Y` and `Z`, so it is dropped and `X`, `Y`, `Z` stay.
2. **Pre-release singles and EPs are dropped whole.** If every song of a single or EP shows up again on one later release, the single or EP is dropped.
   - e.g. SURL's single `Around (한바퀴)` is on the album `of us`, so the single is dropped.
3. **Partial overlaps are removed song by song.** The song stays in one place, chosen like this, and is removed from the rest:
   - Album > EP > single: the copy on the single or EP goes first.
     - e.g. 5 songs of Silica Gel's EP `Machine Boy` stay on the album `POWER ANDRE 99`, and the EP keeps the 1 song left.
   - Between releases of the same kind, the earlier, original one keeps it.
     - e.g. ALEPH's `Synopsis` repeats songs from `Philosophy` and `Renaissance`; those stay on the originals, and `Synopsis` keeps its 1 new song.
     - e.g. SE SO NEON's `<NOW> (English Deluxe)` repeats the Korean originals of `<NOW>`; those stay on `<NOW>`, and the deluxe keeps only the English versions.
4. **Live albums never count as duplicates.** If an album title contains `Live` or `라이브`, its recordings are different, so all of them go in.

Songs are matched by **title**, because YouTube Music gives the same song a different ID on a single and on an album. Case, spacing, punctuation and `(feat. ...)` / `(prod. ...)` credits are ignored. Version tags such as `(Remix)` or `(Acoustic Ver.)` are not, so those versions count as different songs.

`--dry-run` lists every instrumental and duplicate track it leaves out, so you can check before anything is added.
