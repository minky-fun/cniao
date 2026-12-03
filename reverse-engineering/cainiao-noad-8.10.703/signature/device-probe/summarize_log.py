#!/usr/bin/env python3
"""Summarize the newest CNTrace revision 9 session without printing raw log contents."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re

LINE = re.compile(r"^[0-9]+ ([a-z0-9_]+) ([0-9]+)$")


def summarize(text):
    """Use numeric events from the latest revision marker and keep incomplete snapshots distinct."""
    sessions = []
    current = None
    rejected = 0
    for line in text.splitlines():
        match = LINE.fullmatch(line)
        if not match:
            rejected += 1
            continue
        name, raw = match.groups()
        value = int(raw)
        if name == 'probe_revision':
            current = {'revision': value, 'events': []}
            sessions.append(current)
        elif current is not None:
            current['events'].append((name, value))
    if not sessions or sessions[-1]['revision'] != 9:
        raise ValueError('latest session is not CNTrace revision 9')
    events = sessions[-1]['events']
    counts = Counter(name for name, _ in events)
    os_version = {name: value for name, value in events
                  if name in ('device_os_major', 'device_os_minor', 'device_os_patch')}
    snapshots, pending = [], None
    for name, value in events:
        if name == 'snapshot_begin':
            pending = {'sequence': value, 'events': {}}
        elif name == 'snapshot_end':
            if pending is not None and pending['sequence'] == value:
                snapshots.append(pending)
            pending = None
        elif pending is not None and (name.startswith('sdk_') or name.startswith('snapshot_')):
            pending['events'][name] = value
    fields = {}
    for prefix in ('sdk_a8', 'sdk_b8', 'sdk_c8', 'sdk_d8'):
        fields[prefix] = {
            'present_seen': any(item['events'].get(prefix + '_present') == 1 for item in snapshots),
            'callback_match_seen': any(item['events'].get(prefix + '_callback_matches') == 1 for item in snapshots),
            'source_match_seen': any(item['events'].get(prefix + '_matches_source') == 1 for item in snapshots)
                                 if prefix != 'sdk_d8' else None,
            'comparison_samples': sum(prefix + '_matches_source' in item['events'] for item in snapshots),
            'source_mismatch_seen': any(item['events'].get(prefix + '_matches_source') == 0 for item in snapshots)
                                    if prefix != 'sdk_d8' else None,
            'observed_lengths': sorted({item['events'][prefix + '_length'] for item in snapshots
                                        if prefix + '_length' in item['events']}),
        }
    return {
        'probe_revision': 9,
        'target_uuid_match': any(name == 'target_uuid_match' and value == 1 for name, value in events),
        'collection_window_complete': any(name == 'collection_window_complete' and value == 1 for name, value in events),
        'complete_snapshots': len(snapshots), 'incomplete_snapshot_at_end': pending is not None,
        'stages_seen': sorted({item['events']['snapshot_stage'] for item in snapshots
                               if 'snapshot_stage' in item['events']}),
        'helper_present_seen': any(item['events'].get('snapshot_helper_present') == 1 for item in snapshots),
        'metadata_fields': fields,
        'device_os_version_components': os_version,
        'initialization_entries': {name: counts[name] for name in ('main_enter', 'middle_enter', 'security_private_enter')},
        'unified_calls': counts['unified_factors_enter'],
        'unified_x_sign_lengths': sorted({value for name, value in events if name == 'unified_x_sign_length'}),
        'unified_x_mini_wua_lengths': sorted({value for name, value in events if name == 'unified_x_mini_wua_length'}),
        'ignored_non_numeric_lines': rejected,
        'independent_signer_verified': False,
    }


def main():
    """Read the exported device log and emit only the fixed numeric summary schema."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('log', type=Path)
    args = parser.parse_args()
    try:
        result = summarize(args.log.read_text(encoding='utf-8'))
    except (OSError, UnicodeError, ValueError) as error:
        parser.exit(1, f'cannot summarize log: {error}\n')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
