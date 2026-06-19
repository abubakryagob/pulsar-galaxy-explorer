#!/usr/bin/env python3
"""
Generate a realistic Milky Way stellar population for the Pulsar Galaxy Explorer.

Uses an exponential disk model + 4 spiral arms (Reid 2014) + central bulge.
Assigns realistic stellar temperatures via Kroupa IMF and converts to RGB colors.

Output: assets/data/galaxy_stars.js (JS module with positions & colors)
"""

import json
import os
import sys
import time
from pathlib import Path

import numpy as np


# === Milky Way Parameters ===

# Disk
DISK_SCALE_LENGTH = 2.5   # kpc
DISK_SCALE_HEIGHT = 0.3   # kpc (thin disk)
DISK_SCALE_HEIGHT_THICK = 0.9  # kpc (thick disk)
DISK_RADIUS_MAX = 18.0    # kpc
SUN_RADIUS = 8.0          # kpc (observer offset not used, but reference)

# Spiral arms (Reid 2014 - simplified logarithmic model)
ARM_COUNT = 4
PITCH_ANGLE_DEG = 11.5    # degrees
PITCH_ANGLE_RAD = np.radians(PITCH_ANGLE_DEG)
ARM_REF_RADIUS = 5.0      # kpc (reference radius)
ARM_WIDTH_MIN = 0.4       # kpc (inner)
ARM_WIDTH_MAX = 1.2       # kpc (outer)
ARM_START_ANGLES = np.array([0.0, np.pi / 2, np.pi, 3 * np.pi / 2])  # 4 arms
ARM_SCATTER = 0.35        # scatter factor for arm width

# Bulge
BULGE_RADIUS = 1.2        # kpc
BULGE_FLATTENING = 0.6    # boxy/bulge flattening (z/x ratio)

# Stellar populations
FRACTION_IN_ARMS = 0.80   # 80% of disk stars in arms
FRACTION_BULGE = 0.15     # 15% of total stars in bulge
STAR_COUNT = 30000        # total stars to generate


# === Stellar Color Model ===

def kroupa_imf(m):
    """Kroupa (2001) IMF: dN/dm ∝ m^{-α}"""
    alpha = np.where(m < 0.08, 0.3,
                     np.where(m < 0.5, 1.3, 2.3))
    return m ** (-alpha)


def temperature_to_rgb(temp_k):
    """
    Convert stellar temperature (K) to approximate sRGB color.
    Uses a blackbody approximation.
    """
    # Normalize temperature
    t = temp_k / 100.0

    if t <= 66:
        red = 255
    else:
        red = 329.698727446 * (t - 60) ** -0.1332047592
        red = np.clip(red, 0, 255)

    if t <= 66:
        green = 99.4708025861 * np.log(t) - 161.1195681661
        green = np.clip(green, 0, 255)
    else:
        green = 288.1221695283 * (t - 60) ** -0.0755148492
        green = np.clip(green, 0, 255)

    if t >= 66:
        blue = 255
    elif t <= 19:
        blue = 0
    else:
        blue = 138.5177312231 * np.log(t - 10) - 305.0447927307
        blue = np.clip(blue, 0, 255)

    return np.array([red, green, blue]) / 255.0


def generate_stellar_temperatures(n):
    """
    Generate stellar temperatures following a realistic distribution.
    Based on Kroupa IMF + main-sequence mass-temperature relation.
    """
    # Mass range: 0.08 to 100 M_sun
    masses = np.random.uniform(0.08, 100, n * 10)
    weights = kroupa_imf(masses)
    weights /= weights.sum()
    sample = np.random.choice(masses, size=n, p=weights)

    # Mass-temperature relation for main sequence (rough)
    # T ∝ M^0.5 for M < 0.5, T ∝ M^0.8 for 0.5 < M < 2, T ∝ M^1.2 for M > 2
    temp = np.where(sample < 0.5, 3500 * (sample / 0.5) ** 1.2,
                    np.where(sample < 2.0, 3500 * (sample / 0.5) ** 0.6,
                             7000 * (sample / 2.0) ** 0.4))
    # Add some intrinsic scatter
    temp *= np.random.uniform(0.85, 1.15, n)
    # Clamp to stellar temperature range
    temp = np.clip(temp, 2300, 50000)
    return temp, sample


# === Galaxy Generation ===

def log_spiral_radius(theta, arm_start_angle, r_ref=ARM_REF_RADIUS):
    """
    Logarithmic spiral: r = r_ref * exp(b * (theta - theta_0))
    where b = tan(pitch_angle)
    """
    b = np.tan(PITCH_ANGLE_RAD)
    return r_ref * np.exp(b * (theta - arm_start_angle))


def generate_stars():
    """Generate the full Milky Way stellar population."""
    np.random.seed(42)  # reproducible

    n_disk = int(STAR_COUNT * (1 - FRACTION_BULGE))
    n_bulge = STAR_COUNT - n_disk
    n_arm = int(n_disk * FRACTION_IN_ARMS)
    n_disk_bg = n_disk - n_arm

    stars = []

    def add_stars(x, y, z, temp, mass):
        color = temperature_to_rgb(temp)
        # Add random brightness variation (magnitude scatter)
        brightness = np.random.uniform(0.4, 1.0)
        rgb = (color * brightness).tolist()
        stars.append({
            'x': round(float(x), 4),
            'y': round(float(z), 4),  # Three.js uses Y up; map galactic Z to Y
            'z': round(float(y), 4),
            'r': round(rgb[0], 4),
            'g': round(rgb[1], 4),
            'b': round(rgb[2], 4),
            'size': round(np.random.uniform(0.04, 0.15), 4),
        })

    # --- Spiral Arm Stars ---
    temps_arm, masses_arm = generate_stellar_temperatures(n_arm)

    # Sample positions along spiral arms
    arm_progress = np.random.uniform(0, 1, n_arm)
    arm_indices = np.random.randint(0, ARM_COUNT, n_arm)

    for i in range(n_arm):
        arm_idx = arm_indices[i]
        t = arm_progress[i]

        # Radial distance along arm (2-15 kpc)
        radius = 2.0 + t * 13.0

        # Ideal spiral angle at this radius
        b = np.tan(PITCH_ANGLE_RAD)
        theta_ideal = np.log(radius / ARM_REF_RADIUS) / b + ARM_START_ANGLES[arm_idx]

        # Add scatter perpendicular to arm
        arm_width = ARM_WIDTH_MIN + t * (ARM_WIDTH_MAX - ARM_WIDTH_MIN)
        scatter = np.random.normal(0, arm_width * ARM_SCATTER)

        # Scatter perpendicular to spiral direction
        perp_angle = theta_ideal + np.pi / 2
        dx = scatter * np.cos(perp_angle)
        dy = scatter * np.sin(perp_angle)

        x = radius * np.cos(theta_ideal) + dx
        y = radius * np.sin(theta_ideal) + dy

        # Height: thin disk
        z = np.random.normal(0, DISK_SCALE_HEIGHT * (1 + t * 0.5))
        z = np.clip(z, -DISK_SCALE_HEIGHT * 3, DISK_SCALE_HEIGHT * 3)

        add_stars(x, y, z, temps_arm[i], masses_arm[i])

    # --- Background Disk Stars ---
    temps_bg, masses_bg = generate_stellar_temperatures(n_disk_bg)

    radii = np.sqrt(np.random.uniform(0, 1, n_disk_bg)) * DISK_RADIUS_MAX
    angles = np.random.uniform(0, 2 * np.pi, n_disk_bg)

    for i in range(n_disk_bg):
        x = radii[i] * np.cos(angles[i])
        y = radii[i] * np.sin(angles[i])
        # Thick disk component (some stars)
        if np.random.random() < 0.15:
            z = np.random.normal(0, DISK_SCALE_HEIGHT_THICK)
        else:
            z = np.random.normal(0, DISK_SCALE_HEIGHT)
        z = np.clip(z, -1.5, 1.5)
        add_stars(x, y, z, temps_bg[i], masses_bg[i])

    # --- Bulge Stars ---
    temps_blg, masses_blg = generate_stellar_temperatures(n_bulge)

    for i in range(n_bulge):
        # Triaxial boxy bulge
        r = np.random.triangular(0, 0.3, BULGE_RADIUS, size=3)
        if np.random.random() < 0.3:
            r[2] *= BULGE_FLATTENING * 0.5  # more flattened
        else:
            r[2] *= BULGE_FLATTENING
        # Random orientation
        theta = np.random.uniform(0, 2 * np.pi)
        phi = np.arccos(np.random.uniform(-1, 1))
        x = r[0] * np.sin(phi) * np.cos(theta)
        y = r[1] * np.sin(phi) * np.sin(theta)
        z = r[2] * np.cos(phi)

        add_stars(x, y, z, temps_blg[i], masses_blg[i])

    return stars


def output_js(stars, output_path, fetch_timestamp):
    """Write stars as a JavaScript module."""
    os.makedirs(os.path.dirname(output_path) or '.', exist_ok=True)

    content = f'''// Generated Milky Way stellar population
// Generated: {fetch_timestamp}
// Total stars: {len(stars)}
// Model: Exponential disk + 4 spiral arms (Reid 2014) + triaxial bulge
// IMF: Kroupa (2001), Colors: Blackbody temperature → sRGB

export const galaxyStars = {json.dumps(stars, indent=2)};
'''

    with open(output_path, 'w') as f:
        f.write(content)
    return len(stars)


def main():
    script_dir = Path(__file__).parent.resolve()
    project_dir = script_dir.parent
    output_path = str(project_dir / 'assets' / 'data' / 'galaxy_stars.js')

    print(f'Generating {STAR_COUNT} Milky Way stars...')
    sys.stdout.flush()
    start = time.time()

    stars = generate_stars()

    fetch_timestamp = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
    written = output_js(stars, output_path, fetch_timestamp)

    elapsed = time.time() - start
    print(f'Written {written} stars to {output_path} ({elapsed:.1f}s)')


if __name__ == '__main__':
    main()
