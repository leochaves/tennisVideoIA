import argparse
import json
import os
import subprocess
import tempfile


def cut_with_ffmpeg(video, start, end, out_path):
    """Cut a single segment using ffmpeg (fast, no re-encode for same codec)."""
    duration = end - start
    cmd = [
        'ffmpeg', '-y',
        '-ss', str(start),
        '-i', video,
        '-t', str(duration),
        '-c:v', 'libx264', '-preset', 'fast', '-crf', '18',
        '-c:a', 'aac',
        out_path
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('video')
    p.add_argument('segments_json')
    p.add_argument('--out', default=None)
    p.add_argument('--pre', default=None, help='seconds to prepend to each segment at cut time (overrides segments)')
    p.add_argument('--post', default=None, help='seconds to append to each segment at cut time (overrides segments)')
    p.add_argument('--filter-label', default=None,
                   help='keep only segments with this label (e.g. rally, serve, idle). '
                        'Separate multiple with comma: rally,serve')
    args = p.parse_args()

    with open(args.segments_json, 'r', encoding='utf8') as f:
        data = json.load(f)
    segs = data.get('segments', [])
    if not segs:
        print('No segments found in', args.segments_json)
        return

    if args.filter_label:
        allowed = {l.strip() for l in args.filter_label.split(',')}
        before = len(segs)
        segs = [s for s in segs if s.get('label', 'idle') in allowed]
        print(f'Label filter "{args.filter_label}": {before} → {len(segs)} segments')

    pre = float(args.pre) if args.pre is not None else 0.0
    post = float(args.post) if args.post is not None else 0.0

    out_path = args.out or args.video.rsplit('.', 1)[0] + '_play.mp4'

    # get total duration via ffprobe
    probe = subprocess.run(
        ['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
         '-of', 'default=noprint_wrappers=1:nokey=1', args.video],
        capture_output=True, text=True
    )
    total_duration = float(probe.stdout.strip()) if probe.returncode == 0 else 1e9

    with tempfile.TemporaryDirectory() as tmpdir:
        part_files = []
        for i, s in enumerate(segs):
            # aceita tanto 'start'/'end' (point_segments.py) quanto 'start_time'/'end_time'
            s_start = s.get('start', s.get('start_time', 0.0))
            s_end   = s.get('end',   s.get('end_time',   0.0))
            start = max(0.0, s_start - pre)
            end = min(total_duration, s_end + post)
            part = os.path.join(tmpdir, f'part_{i:04d}.mp4')
            print(f'  [{i+1}/{len(segs)}] {start:.1f}s – {end:.1f}s  ({end-start:.1f}s)')
            cut_with_ffmpeg(args.video, start, end, part)
            part_files.append(part)

        # write concat list
        list_file = os.path.join(tmpdir, 'list.txt')
        with open(list_file, 'w') as lf:
            for pf in part_files:
                lf.write(f"file '{pf}'\n")

        print('Concatenating', len(part_files), 'segments →', out_path)
        subprocess.run(
            ['ffmpeg', '-y', '-f', 'concat', '-safe', '0', '-i', list_file,
             '-c', 'copy', out_path],
            check=True
        )

    print('Done:', out_path)


if __name__ == '__main__':
    main()

