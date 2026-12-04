"""HQ copy for the app's optional «جودة عالية» (streamed only when the reader chooses it).
Same source and same timings as the in-app audio; only the bitrate differs (KBPS env, default 32, VBR).
Original notes:
Runs ONCE on GitHub Actions (audio.yml): Minshawi murattal from mp3quran.net -> 114 x Opus in WebM + ayah timings.
The result is published as GitHub Release `audio-v1` and never re-encoded again, so every app update ships the
very same audio bytes (Google Play then sends users only the code/text that changed).

Rules (from Turki): no trimming or editing of the recitation; every surah keeps its duration (< 0.5 s difference);
the whole recitation must fit in 185 MB; bitrate never below 12 kbps (stop and ask instead)."""
import json, os, subprocess, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor

READ = 112                     # mp3quran: محمد صديق المنشاوي - حفص عن عاصم - مرتل (moshaf 112, timing read 112)
SERVER = 'https://cdn.mp3quran.net/audio/muhammad-minshawi/r1/'
BUDGET = 185 * 1000 * 1000     # bytes for all 114 files
MIN_KBPS, MAX_KBPS = 12, 32
SRC, OUT = 'audio_src', 'audio_out'
os.makedirs(SRC, exist_ok=True); os.makedirs(OUT, exist_ok=True)
UA = {'User-Agent': 'mushaf-offline-build (contact@codblox.com)'}


def get(url, path=None, tries=6):
    for i in range(tries):
        try:
            data = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=120).read()
            if path:
                open(path + '.part', 'wb').write(data); os.replace(path + '.part', path)
            return data
        except Exception as e:  # noqa: BLE001
            print('retry', url, e, flush=True); time.sleep(5 * (i + 1))
    sys.exit('download failed: ' + url)


def duration(path):
    r = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', path],
                       capture_output=True, text=True, check=True)
    return float(r.stdout.strip())


# 1) the official server + timing list must still be what we checked
reciter = json.loads(get('https://mp3quran.net/api/v3/reciters?language=ar&reciter=112'))['reciters'][0]
moshaf = [m for m in reciter['moshaf'] if m['id'] == READ][0]
assert moshaf['server'].rstrip('/') + '/' == SERVER and 'مرتل' in moshaf['name'], moshaf
assert int(moshaf['surah_total']) == 114

# 2) download the 114 surahs and their ayah timings
def fetch(s):
    mp3 = f'{SRC}/{s:03d}.mp3'
    if not os.path.exists(mp3):
        get(f'{SERVER}{s:03d}.mp3', mp3)
    tj = f'{SRC}/{s:03d}.json'
    if not os.path.exists(tj):
        get(f'https://mp3quran.net/api/v3/ayat_timing?surah={s}&read={READ}', tj)
    return s

with ThreadPoolExecutor(6) as ex:
    list(ex.map(fetch, range(1, 115)))

src_dur = {s: duration(f'{SRC}/{s:03d}.mp3') for s in range(1, 115)}
total = sum(src_dur.values())
# constant bitrate + 60 ms frames: the size is predictable (VBR overshot to 203 MB on the first try);
# WebM framing adds about 0.8 kbps on top of the Opus bitrate at 60 ms frames (measured)
kbps = int(os.environ.get('KBPS', '32'))      # HQ: fixed bitrate, no size budget (streamed, not in the app)
BUDGET = 10 ** 12
print(f'total recitation: {total / 3600:.2f} h ({total:.0f} s) -> {kbps} kbps VBR', flush=True)

# 3) encode: Opus mono, constant bitrate, in WebM (plays on Android 5+; .ogg needs Android 10), no trimming or filtering
def enc(s):
    out = f'{OUT}/{s:03d}.webm'
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', f'{SRC}/{s:03d}.mp3', '-vn', '-ac', '1', '-c:a', 'libopus',
                    '-b:a', f'{kbps}k', '-vbr', 'on', '-frame_duration', '20', '-map_metadata', '-1', '-f', 'webm', out], check=True)
    return s

with ThreadPoolExecutor(os.cpu_count() or 2) as ex:
    list(ex.map(enc, range(1, 115)))

# 4) checks: same duration for every surah, timings inside the audio, size within budget
bad, timing = [], {}
for s in range(1, 115):
    d_out = duration(f'{OUT}/{s:03d}.webm')
    if abs(d_out - src_dur[s]) >= 0.5:
        bad.append(f'{s}: {src_dur[s]:.2f}s -> {d_out:.2f}s')
    t = json.load(open(f'{SRC}/{s:03d}.json', encoding='utf-8'))
    t = {int(a['ayah']): int(a['start_time']) for a in t}   # milliseconds; ayah 0 = opening (basmala) if present
    n = max(t)
    assert sorted(k for k in t if k > 0) == list(range(1, n + 1)), f'surah {s}: ayah list has gaps'
    starts = [t.get(0)] + [t[k] for k in range(1, n + 1)]
    seq = [x for x in starts if x is not None]
    assert seq == sorted(seq), f'surah {s}: timings not in order'
    assert seq[-1] / 1000 < d_out, f'surah {s}: last ayah starts after the audio ends'
    timing[s] = starts
if bad:
    sys.exit('STOP: duration changed after encoding: ' + '; '.join(bad))
size = sum(os.path.getsize(f'{OUT}/{s:03d}.webm') for s in range(1, 115))
assert size <= BUDGET, f'audio is {size / 1e6:.1f} MB > {BUDGET / 1e6:.0f} MB'

json.dump(timing, open(f'{OUT}/timing.json', 'w'), separators=(',', ':'))
report = {'reciter': 'محمد صديق المنشاوي - مرتل - حفص عن عاصم', 'source': SERVER, 'read': READ,
          'hours': round(total / 3600, 2), 'kbps': kbps, 'bytes': size, 'mb': round(size / 1e6, 1),
          'max_duration_diff_s': round(max(abs(duration(f'{OUT}/{s:03d}.webm') - src_dur[s]) for s in range(1, 115)), 3)}
json.dump(report, open(f'{OUT}/report.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
print(json.dumps(report, ensure_ascii=False))
