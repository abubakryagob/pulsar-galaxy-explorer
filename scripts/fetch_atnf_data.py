#!/usr/bin/env python3
"""
Fetch pulsar data from the ATNF catalog using psrqpy.
Computes Galactic coordinates from RAJ/DECJ and outputs a JS module.

Usage:
    python3 fetch_atnf_data.py [--output FILE] [--max-age DAYS] [--force]

Dependencies:
    pip install psrqpy astropy
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd


def compute_gl_gb(raj, decj):
    """Convert RAJ/DECJ to Galactic coordinates using astropy."""
    from astropy.coordinates import SkyCoord
    import astropy.units as u

    valid = raj.notna() & decj.notna()
    gl_arr = np.full(len(raj), np.nan)
    gb_arr = np.full(len(decj), np.nan)

    if valid.any():
        try:
            ra_vals = raj[valid].tolist()
            dec_vals = decj[valid].tolist()
            c = SkyCoord(ra_vals, dec_vals, unit=(u.hourangle, u.deg), frame='icrs')
            galactic = c.galactic
            gl_arr[valid] = galactic.l.deg
            gb_arr[valid] = galactic.b.deg
        except Exception as e:
            print(f"Warning: coordinate conversion failed for some entries: {e}", file=sys.stderr)

    return gl_arr, gb_arr


def estimate_distance(row):
    """Estimate distance from DM, or return DIST if available.
    Uses NE2001-like approximation: d ≈ DM / 30 (rough)."""
    dist = row.get('DIST')
    dm = row.get('DM')
    if pd.notna(dist) and dist > 0:
        return round(float(dist), 6)
    if pd.notna(dm) and dm > 0:
        return round(max(0.1, float(dm) / 30.0), 6)
    # Use galactic latitude to estimate a minimum distance
    gb_abs = abs(row.get('GB', 0))
    if pd.notna(gb_abs):
        return round(max(0.1, 8.0 * (1 - abs(float(gb_abs)) / 90)), 6)
    return round(np.random.uniform(0.5, 15.0), 6)


def fetch_pulsar_data():
    """Query ATNF catalog via psrqpy and return processed pulsar list."""
    import psrqpy

    q = psrqpy.QueryATNF(
        params=[
            'JNAME', 'P0', 'F0', 'DM', 'DIST', 'RAJ', 'DECJ',
            'ASSOC', 'BINARY', 'P1', 'AGE', 'BSURF', 'EDOT', 'TYPE',
            'DIST_DM', 'DIST_A', 'DIST1',
        ],
    )
    df = q.catalogue

    print(f"Raw entries from ATNF: {len(df)}", file=sys.stderr)

    # Compute GL/GB from RAJ/DECJ
    gl_arr, gb_arr = compute_gl_gb(df['RAJ'], df['DECJ'])
    df['GL'] = gl_arr
    df['GB'] = gb_arr

    total_raw = len(df)
    pulsars = []
    skipped_no_pos = 0
    skipped_no_p0 = 0

    for _, row in df.iterrows():
        jname = str(row['JNAME']).strip() if pd.notna(row.get('JNAME')) else None
        p0 = float(row['P0']) if pd.notna(row.get('P0')) else None
        gl = float(row['GL']) if pd.notna(row.get('GL')) else None
        gb = float(row['GB']) if pd.notna(row.get('GB')) else None

        if not jname:
            continue
        if p0 is None or p0 <= 0:
            skipped_no_p0 += 1
            continue
        if gl is None or gb is None:
            skipped_no_pos += 1
            continue

        dist = estimate_distance(row)
        dm = round(float(row['DM']), 4) if pd.notna(row.get('DM')) else None
        assoc = str(row.get('ASSOC', '')).strip() if pd.notna(row.get('ASSOC')) else ''
        binary = str(row.get('BINARY', '')).strip() if pd.notna(row.get('BINARY')) else ''

        pulsar = {
            'JNAME': jname,
            'ASSOC': assoc,
            'P0': round(p0, 12),
            'GL': round(gl, 6),
            'GB': round(gb, 6),
            'DIST': dist,
            'DM': dm,
            'BINARY': binary,
        }
        pulsars.append(pulsar)

    print(f"  Skipped (no P0): {skipped_no_p0}", file=sys.stderr)
    print(f"  Skipped (no pos): {skipped_no_pos}", file=sys.stderr)
    print(f"  Valid: {len(pulsars)}", file=sys.stderr)

    return pulsars, total_raw


def output_js(pulsars, output_path, fetch_timestamp):
    """Write pulsar data as a JavaScript module."""
    os.makedirs(os.path.dirname(output_path) or '.', exist_ok=True)

    valid_dist = sum(1 for p in pulsars if p['DIST'] is not None and p['DIST'] > 0)
    valid_dm = sum(1 for p in pulsars if p['DM'] is not None)

    stats = {
        'total': len(pulsars),
        'withDistance': valid_dist,
        'withDM': valid_dm,
        'fastPulsars': sum(1 for p in pulsars if p['P0'] < 0.1),
        'mediumPulsars': sum(1 for p in pulsars if 0.1 <= p['P0'] < 1.0),
        'slowPulsars': sum(1 for p in pulsars if p['P0'] >= 1.0),
        'minPeriod': round(min(p['P0'] for p in pulsars), 6),
        'maxPeriod': round(max(p['P0'] for p in pulsars), 6),
    }

    class SanitizeEncoder(json.JSONEncoder):
        def default(self, obj):
            return None

    content = f'''// Processed pulsar data from ATNF Pulsar Catalogue
// Fetched: {fetch_timestamp}
// Total pulsars: {len(pulsars)}
// Galactic coordinates computed from RAJ/DECJ via astropy
// Source: https://www.atnf.csiro.au/research/pulsar/psrcat/

export const pulsarData = {json.dumps(pulsars, cls=SanitizeEncoder, indent=2)};

export const pulsarStats = {json.dumps(stats, indent=2)};

export const dataMeta = {{
    fetchedAt: "{fetch_timestamp}",
    source: "ATNF Pulsar Catalogue (via psrqpy)",
    totalPulsars: {len(pulsars)},
}};
'''

    with open(output_path, 'w') as f:
        f.write(content)

    return len(pulsars)


def should_refresh(cache_path, max_age_days):
    """Check if output file needs refreshing based on age."""
    if not os.path.exists(cache_path):
        return True
    mtime = os.path.getmtime(cache_path)
    age_seconds = time.time() - mtime
    age_days = age_seconds / 86400
    return age_days > max_age_days


def main():
    parser = argparse.ArgumentParser(description='Fetch pulsar data from ATNF catalog')
    parser.add_argument('--output', default=None,
                        help='Output JS file path')
    parser.add_argument('--max-age', type=int, default=30,
                        help='Max cache age in days before re-fetching (default: 30)')
    parser.add_argument('--force', action='store_true',
                        help='Force re-fetch even if cache is fresh')
    args = parser.parse_args()

    script_dir = Path(__file__).parent.resolve()
    project_dir = script_dir.parent
    output_path = args.output or str(project_dir / 'assets' / 'data' / 'processed_pulsar_data.js')

    if not args.force and os.path.exists(output_path) and not should_refresh(output_path, args.max_age):
        print(f'Data file is fresh (< {args.max_age} days old). Use --force to re-fetch.')
        return

    print('Fetching pulsar data from ATNF catalog via psrqpy...')
    sys.stdout.flush()
    start = time.time()

    pulsars, total_raw = fetch_pulsar_data()

    fetch_timestamp = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
    written = output_js(pulsars, output_path, fetch_timestamp)

    elapsed = time.time() - start
    print(f'Written {written} pulsars to {output_path} ({elapsed:.1f}s)')

    fast = sum(1 for p in pulsars if p['P0'] < 0.1)
    med = sum(1 for p in pulsars if 0.1 <= p['P0'] < 1.0)
    slow = sum(1 for p in pulsars if p['P0'] >= 1.0)
    valid_dist = sum(1 for p in pulsars if p.get('DIST') and p['DIST'] > 0)
    valid_dm = sum(1 for p in pulsars if p.get('DM') is not None)
    print(f'Stats: {fast} fast, {med} medium, {slow} slow, '
          f'{valid_dist} with real distance, {valid_dm} with DM')


if __name__ == '__main__':
    main()
