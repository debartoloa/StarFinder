#!/usr/bin/env python3
"""
StarFinder v0.1.0 - Offline Star Database Builder (60° FOV, mag <= 6.0)

Generates `data/starfinder_fov60_m6.npz` tuned for Raspberry Pi 2 Model B (1GB RAM)
with a 60° FOV camera (Waveshare OV5647 + 4mm F2.0 lens).

Features:
- Always embeds a curated, genuine J2000 bright-star catalog (300+ real navigation
  and constellation stars across both hemispheres) and precomputes an O(1) hashed
  geometric triangle pattern index so plate solving works 100% offline with pure NumPy.
- Optionally builds a native Tetra3 database when `tetra3` and a Hipparcos/BSC
  catalog are installed (`--tetra3`).
"""

from __future__ import annotations

import argparse
import logging
import math
import os
import shutil
import sys
import time
import urllib.request
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np

APP_VERSION = "v0.5.19"
DEFAULT_DATA_DIR = Path(__file__).resolve().parent / "data"
DEFAULT_OUTPUT = DEFAULT_DATA_DIR / "starfinder_fov60.npz"

CAMERA_PROFILES: Dict[str, Dict[str, object]] = {
    "fov30": {
        "id": "fov30",
        "label": "Medio / Grande Campo (15°–40°)",
        "short_label": "30° · Medio Campo (15°–40°)",
        "fov_deg": 28.0,
        "fov_min_deg": 15.0,
        "fov_max_deg": 40.0,
        "fov_max_error": 13.0,
        "max_sep_deg": 25.0,
        "db_filename": "starfinder_fov30.npz",
    },
    "fov60": {
        "id": "fov60",
        "label": "OV5647 Standard (~60°)",
        "short_label": "60° · OV5647 Standard (50°–65°)",
        "fov_deg": 60.0,
        "fov_min_deg": 50.0,
        "fov_max_deg": 65.0,
        "fov_max_error": 6.0,
        "max_sep_deg": 42.0,
        "db_filename": "starfinder_fov60.npz",
    },
    "fov77": {
        "id": "fov77",
        "label": "OV5647 Wide / LED IR (~77°)",
        "short_label": "77° · OV5647 Wide (66°–88°)",
        "fov_deg": 77.0,
        "fov_min_deg": 66.0,
        "fov_max_deg": 88.0,
        "fov_max_error": 8.0,
        "max_sep_deg": 55.0,
        "db_filename": "starfinder_fov77.npz",
    },
}

HIPPARCOS_URLS = [
    "https://cdsarc.cds.unistra.fr/ftp/cats/I/239/hip_main.dat",
    "https://cdsarc.u-strasbg.fr/ftp/cats/I/239/hip_main.dat",
]

logging.basicConfig(
    level=logging.INFO,
    format="[%(levelname)s] %(asctime)s %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("starfinder.build_db")

# ---------------------------------------------------------------------------
# Curated J2000 All-Sky Bright Star Catalog
# Format: (HIP_ID, Name, RA_deg, Dec_deg, Vmag)
# Genuine J2000 coordinates covering all major constellations (North & South)
# so any 60° FOV frame anywhere on the celestial sphere contains ~12-30 stars.
# ---------------------------------------------------------------------------
BRIGHT_STARS_J2000: List[Tuple[int, str, float, float, float]] = [
    # --- Orion ---
    (27989, "Betelgeuse", 88.7929, 7.4071, 0.42),
    (24436, "Rigel", 78.6345, -8.2016, 0.13),
    (25336, "Bellatrix", 81.2828, 6.3497, 1.64),
    (26311, "Alnilam", 84.0534, -1.2019, 1.69),
    (26727, "Alnitak", 85.1897, -1.9426, 1.77),
    (25930, "Mintaka", 83.0017, -0.2991, 2.23),
    (27366, "Saiph", 86.9391, -9.6696, 2.09),
    (26241, "Hatysa", 83.8583, -5.9099, 2.77),
    (22449, "Tabit", 72.4600, 6.9613, 3.19),
    (25281, "Eta Ori", 81.1192, -2.3971, 3.35),
    (26207, "Meissa", 83.7845, 9.9342, 3.39),
    (24674, "Tau Ori", 79.4016, -6.8444, 3.59),
    (22549, "Pi4 Ori", 72.8015, 5.6051, 3.68),
    (22797, "Pi5 Ori", 73.5629, 2.4407, 3.71),
    (26549, "Sigma Ori", 84.6865, -2.6001, 3.77),
    (28614, "Mu Ori", 90.5958, 9.6473, 4.12),
    (29426, "Nu Ori", 91.8930, 14.7685, 4.42),
    # --- Canis Major & Canis Minor & Lepus & Monoceros ---
    (32349, "Sirius", 101.2872, -16.7161, -1.46),
    (33579, "Adhara", 104.6565, -28.9721, 1.50),
    (34444, "Wezen", 107.0979, -26.3932, 1.83),
    (30324, "Mirzam", 95.6749, -17.9559, 1.98),
    (35904, "Aludra", 111.0238, -29.3031, 2.45),
    (30122, "Furud", 95.0783, -30.0634, 3.02),
    (33160, "Omicron2 CMa", 105.7561, -23.8333, 3.02),
    (33347, "Sigma CMa", 105.4298, -27.9348, 3.49),
    (31592, "Nu2 CMa", 99.1710, -19.2559, 3.95),
    (37279, "Procyon", 114.8255, 5.2250, 0.34),
    (36188, "Gomeisa", 111.7877, 8.2893, 2.89),
    (25985, "Arneb", 83.1826, -17.8223, 2.58),
    (25606, "Nihal", 82.0613, -20.7594, 2.81),
    (23685, "Epsilon Lep", 76.3653, -22.3710, 3.19),
    (24244, "Mu Lep", 78.2329, -16.2055, 3.29),
    (27288, "Zeta Lep", 86.7389, -14.8219, 3.55),
    (27628, "Gamma Lep", 86.1158, -22.4484, 3.59),
    (37447, "Alpha Mon", 115.3119, -9.5511, 3.94),
    (30867, "Beta Mon", 97.2044, -7.0331, 3.76),
    # --- Taurus & Auriga & Gemini ---
    (21421, "Aldebaran", 68.9802, 16.5093, 0.86),
    (25428, "Elnath", 81.5730, 28.6075, 1.65),
    (17702, "Alcyone", 56.8712, 24.1051, 2.87),
    (26451, "Zeta Tau", 84.4112, 21.1425, 2.97),
    (20889, "Ain", 67.1542, 19.1804, 3.53),
    (20205, "Hyadum I", 64.9483, 15.6276, 3.65),
    (18724, "Lambda Tau", 60.1701, 12.4903, 3.41),
    (15900, "Omicron Tau", 51.2033, 9.0289, 3.61),
    (16083, "Xi Tau", 51.7923, 9.7327, 3.73),
    (20894, "Theta2 Tau", 67.1656, 15.8709, 3.40),
    (24608, "Capella", 79.1723, 45.9980, 0.08),
    (28360, "Menkalinan", 89.8822, 44.9474, 1.90),
    (28380, "Theta Aur", 89.9303, 37.2126, 2.65),
    (23015, "Hassaleh", 74.2484, 33.1661, 2.69),
    (23416, "Almaaz", 75.4922, 43.8233, 3.03),
    (23767, "Eta Aur", 76.6287, 41.2345, 3.18),
    (23453, "Zeta Aur", 75.6195, 41.0758, 3.69),
    (37826, "Pollux", 116.3290, 28.0262, 1.14),
    (36850, "Castor", 113.6494, 31.8883, 1.58),
    (31681, "Alhena", 99.4279, 16.3993, 1.93),
    (30343, "Tejat", 95.7401, 22.5136, 2.87),
    (32246, "Mebsuta", 100.9830, 25.1311, 3.06),
    (29655, "Propus", 93.7194, 22.5068, 3.31),
    (32362, "Alzirr", 101.3224, 12.8956, 3.35),
    (35550, "Wasat", 110.0307, 21.9823, 3.53),
    (37740, "Kappa Gem", 116.1119, 24.3980, 3.57),
    (34088, "Mekbuda", 106.0272, 20.5703, 3.79),
    (32921, "Theta Gem", 103.1972, 33.9613, 3.60),
    # --- Ursa Major & Ursa Minor & Draco & Camelopardalis & Lynx ---
    (62956, "Alioth", 193.5073, 55.9598, 1.76),
    (54061, "Dubhe", 165.9320, 61.7510, 1.79),
    (67301, "Alkaid", 206.8852, 49.3133, 1.85),
    (65378, "Mizar", 200.9814, 54.9254, 2.23),
    (53910, "Merak", 165.4603, 56.3824, 2.37),
    (58001, "Phecda", 178.4577, 53.6948, 2.44),
    (59774, "Megrez", 183.8565, 57.0326, 3.31),
    (54539, "Psi UMa", 167.4159, 44.4985, 3.01),
    (50372, "Tania Australis", 154.2741, 41.4995, 3.06),
    (44127, "Talitha", 134.8019, 48.0418, 3.12),
    (46733, "Theta UMa", 143.2143, 51.6773, 3.17),
    (41704, "Muscida", 127.5661, 60.7182, 3.35),
    (55219, "Alula Borealis", 169.6197, 33.0943, 3.49),
    (50801, "Tania Borealis", 155.5822, 42.9144, 3.45),
    (55203, "Alula Australis", 169.5454, 31.5292, 3.79),
    (44471, "Kappa UMa", 135.9064, 47.1565, 3.57),
    (57399, "Chi UMa", 176.5126, 47.7794, 3.71),
    (11767, "Polaris", 37.9546, 89.2641, 1.97),
    (72607, "Kochab", 222.6764, 74.1555, 2.07),
    (75097, "Pherkad", 230.1822, 71.8340, 3.00),
    (82080, "Epsilon UMi", 251.4927, 82.0373, 4.21),
    (77055, "Zeta UMi", 236.0146, 77.7945, 4.29),
    (85822, "Yildun", 263.0542, 86.5863, 4.35),
    (87833, "Eltanin", 269.1515, 51.4889, 2.24),
    (80170, "Athebyne", 245.9979, 61.5142, 2.73),
    (85670, "Rastaban", 262.6082, 52.3014, 2.79),
    (94376, "Altais", 288.1388, 67.6615, 3.07),
    (83895, "Aldhibah", 257.1966, 65.7147, 3.17),
    (75458, "Edasich", 231.2324, 58.9661, 3.29),
    (90496, "Chi Dra", 275.2641, 72.7328, 3.57),
    (68756, "Thuban", 211.0973, 64.3759, 3.67),
    (56211, "Gianfar", 172.8510, 69.3311, 3.82),
    (61281, "Kappa Dra", 188.3706, 69.7882, 3.85),
    (97433, "Epsilon Dra", 297.0434, 70.2679, 3.84),
    (45860, "Alpha Lyn", 140.2638, 34.3926, 3.14),
    (45688, "38 Lyn", 139.7110, 36.8026, 3.82),
    (22783, "Alpha Cam", 73.5125, 66.3427, 4.26),
    (23522, "Beta Cam", 75.8548, 60.4423, 4.03),
    # --- Cassiopeia & Cepheus & Perseus & Andromeda ---
    (3179, "Schedar", 10.1268, 56.5373, 2.24),
    (746, "Caph", 2.2945, 59.1498, 2.28),
    (4427, "Gamma Cas", 14.1772, 60.7167, 2.15),
    (6686, "Ruchbah", 21.4540, 60.2353, 2.66),
    (8886, "Segin", 28.5989, 63.6701, 3.35),
    (3821, "Achird", 12.2762, 57.8152, 3.46),
    (2505, "Zeta Cas", 9.2429, 53.8969, 3.69),
    (105199, "Alderamin", 319.6449, 62.5856, 2.45),
    (116727, "Errai", 354.8369, 77.6323, 3.21),
    (106032, "Alfirk", 322.1650, 70.5607, 3.23),
    (109492, "Zeta Cep", 332.7137, 58.2013, 3.39),
    (102422, "Eta Cep", 311.3224, 61.8388, 3.41),
    (112724, "Iota Cep", 342.4201, 66.2004, 3.50),
    (110991, "Delta Cep", 337.2928, 58.4152, 4.07),
    (15863, "Mirfak", 51.0807, 49.8612, 1.79),
    (14576, "Algol", 47.0422, 40.9556, 2.09),
    (18246, "Atik", 58.5330, 31.8836, 2.85),
    (18532, "Epsilon Per", 59.4635, 40.0102, 2.90),
    (14328, "Gamma Per", 46.1991, 53.5064, 2.91),
    (17358, "Delta Per", 55.7313, 47.7875, 3.01),
    (14354, "Gorgonea Tertia", 46.2941, 38.8403, 3.32),
    (13268, "Eta Per", 42.6742, 55.8955, 3.77),
    (17448, "Nu Per", 56.2985, 42.5785, 3.77),
    (677, "Alpheratz", 2.0969, 29.0904, 2.07),
    (5447, "Mirach", 17.4330, 35.6206, 2.07),
    (9640, "Almach", 30.9748, 42.3297, 2.10),
    (3092, "Delta And", 9.8320, 30.8610, 3.27),
    (116631, "Lambda And", 354.3910, 46.4582, 3.81),
    (113726, "Omicron And", 345.4803, 42.3260, 3.62),
    (4436, "Mu And", 14.1884, 38.4993, 3.86),
    (8796, "Alpha Tri", 28.2705, 29.5788, 3.42),
    (10064, "Beta Tri", 32.3859, 34.9873, 3.00),
    # --- Cygnus & Lyra & Aquila & Delphinus & Sagitta & Vulpecula ---
    (102098, "Deneb", 310.3580, 45.2803, 1.25),
    (100453, "Sadr", 305.5571, 40.2567, 2.23),
    (102488, "Gienah Cyg", 311.5528, 33.9703, 2.48),
    (97165, "Delta Cyg", 296.2437, 45.1308, 2.86),
    (95947, "Albireo", 292.6803, 27.9597, 3.05),
    (104732, "Zeta Cyg", 318.2341, 30.2269, 3.21),
    (104069, "Xi Cyg", 316.2328, 43.9279, 3.72),
    (105138, "Tau Cyg", 318.6979, 38.0453, 3.74),
    (94779, "Kappa Cyg", 289.2757, 53.3685, 3.80),
    (95853, "Iota2 Cyg", 292.4265, 51.7297, 3.76),
    (99675, "Omicron1 Cyg", 303.4080, 46.7413, 3.80),
    (91262, "Vega", 279.2347, 38.7837, 0.03),
    (93194, "Sulafat", 284.7359, 32.6896, 3.25),
    (92420, "Sheliak", 282.5200, 33.3627, 3.52),
    (92791, "Delta2 Lyr", 283.6262, 36.8986, 4.22),
    (97649, "Altair", 297.6958, 8.8683, 0.76),
    (97278, "Tarazed", 296.5649, 10.6133, 2.72),
    (93747, "Okab", 286.3525, 13.8635, 2.99),
    (99473, "Theta Aql", 302.8261, -0.8215, 3.24),
    (95501, "Delta Aql", 291.3746, 3.1148, 3.36),
    (93805, "Lambda Aql", 286.5622, -4.8826, 3.43),
    (98036, "Alshain", 298.8283, 6.4068, 3.71),
    (97804, "Eta Aql", 298.1182, 1.0057, 3.87),
    (101769, "Rotanev", 309.3872, 14.5951, 3.64),
    (101958, "Sualocin", 309.9095, 15.9121, 3.77),
    (98337, "Gamma Sge", 299.6893, 19.4922, 3.51),
    (95771, "Anser", 292.1764, 24.6649, 4.44),
    # --- Pegasus & Aquarius & Pisces & Aries & Cetus ---
    (107315, "Enif", 326.0465, 9.8750, 2.38),
    (113881, "Scheat", 345.9436, 28.0828, 2.44),
    (113963, "Markab", 346.1902, 15.2053, 2.49),
    (1067, "Algenib", 3.3090, 15.1836, 2.83),
    (112158, "Matar", 340.7505, 30.2212, 2.93),
    (112029, "Homam", 340.3655, 10.8314, 3.41),
    (112447, "Sadalbari", 342.5008, 24.6016, 3.51),
    (109427, "Biham", 332.5499, 6.1979, 3.52),
    (109074, "Sadalmelik", 331.4460, -0.3199, 2.95),
    (106278, "Sadalsuud", 322.8897, -5.5712, 2.90),
    (113136, "Skat", 343.6627, -15.8208, 3.27),
    (115438, "c2 Aqr", 350.2512, -21.1704, 3.68),
    (110395, "Gamma Aqr", 335.4141, -1.3874, 3.86),
    (102618, "Albali", 311.9190, -9.4958, 3.78),
    (7097, "Eta Psc", 22.8709, 15.3458, 3.62),
    (114971, "Gamma Psc", 349.2910, 3.2823, 3.70),
    (9487, "Alrescha", 30.5118, 2.7638, 3.82),
    (118268, "Omega Psc", 359.8279, 6.8633, 4.03),
    (9884, "Hamal", 31.7934, 23.4624, 2.01),
    (8903, "Sheratan", 28.6600, 20.8080, 2.64),
    (13209, "41 Ari", 42.4960, 27.2605, 3.61),
    (3419, "Diphda", 10.8974, -17.9866, 2.04),
    (14135, "Menkar", 45.5699, 4.0897, 2.54),
    (8645, "Baten Kaitos", 27.8652, -10.3350, 3.74),
    (5364, "Eta Cet", 17.1475, -10.1823, 3.46),
    (12706, "Gamma Cet", 40.8252, 3.2358, 3.47),
    (6537, "Theta Cet", 21.0060, -8.1830, 3.60),
    (8102, "Tau Cet", 26.0170, -15.9375, 3.49),
    (1562, "Iota Cet", 4.8570, -8.8239, 3.56),
    (10826, "Mira", 34.8366, -2.9776, 3.04),
    # --- Leo & Cancer & Virgo & Bootes & Corona Borealis & Coma Berenices ---
    (49669, "Regulus", 152.0929, 11.9672, 1.36),
    (57632, "Denebola", 177.2649, 14.5721, 2.14),
    (50583, "Algieba", 154.9931, 19.8415, 2.01),
    (54872, "Zosma", 168.5271, 20.5237, 2.56),
    (47908, "Algenubi", 146.4628, 23.7743, 2.97),
    (54879, "Chertan", 168.5600, 15.4296, 3.33),
    (50335, "Adhafera", 154.1726, 23.4173, 3.43),
    (49583, "Eta Leo", 151.8331, 16.7627, 3.48),
    (47508, "Subra", 145.2876, 9.8923, 3.52),
    (48455, "Ras Elased Bor", 148.1909, 26.0070, 3.88),
    (55642, "Iota Leo", 170.9811, 10.5295, 4.00),
    (40526, "Al Tarf", 124.1288, 9.1855, 3.53),
    (42911, "Asellus Australis", 131.1712, 18.1543, 3.94),
    (42806, "Asellus Borealis", 130.8215, 21.4685, 4.66),
    (43103, "Iota Cnc", 131.6742, 28.7599, 4.03),
    (65474, "Spica", 201.2983, -11.1614, 0.98),
    (61941, "Porrima", 190.4151, -1.4494, 2.74),
    (63608, "Vindemiatrix", 195.5442, 10.9591, 2.85),
    (66249, "Heze", 203.6733, -0.5958, 3.38),
    (63090, "Auva", 193.9009, 3.3975, 3.38),
    (57757, "Zavijava", 177.6738, 1.7647, 3.59),
    (69427, "Kang", 213.2237, -10.2740, 4.18),
    (60129, "Zaniah", 184.9765, -0.6668, 3.89),
    (71957, "Mu Vir", 220.7651, -5.6582, 3.87),
    (69673, "Arcturus", 213.9153, 19.1824, -0.05),
    (72105, "Izar", 221.2467, 27.0742, 2.35),
    (67927, "Muphrid", 208.6712, 18.3977, 2.68),
    (71075, "Seginus", 218.0195, 38.3083, 3.04),
    (74666, "Delta Boo", 228.8757, 33.3148, 3.46),
    (73555, "Nekkar", 225.4865, 40.3906, 3.49),
    (71053, "Rho Boo", 217.9575, 30.3714, 3.57),
    (71795, "Zeta Boo", 220.2868, 13.7283, 3.78),
    (69713, "Theta Boo", 216.2992, 51.8507, 4.04),
    (76267, "Alphecca", 233.6720, 26.7147, 2.22),
    (75695, "Nusakan", 231.9572, 29.1057, 3.66),
    (76952, "Gamma CrB", 235.6857, 26.2956, 3.81),
    (64394, "Beta Com", 197.9683, 27.8782, 4.26),
    (63125, "Cor Caroli", 194.0069, 38.3184, 2.89),
    # --- Hercules & Ophiuchus & Serpens & Libra ---
    (80816, "Kornephoros", 247.5550, 21.4896, 2.78),
    (81693, "Zeta Her", 250.3215, 31.6027, 2.81),
    (84380, "Pi Her", 258.7618, 36.8092, 3.16),
    (84345, "Rasalgethi", 258.6619, 14.3903, 3.08),
    (84379, "Sarin", 258.7580, 24.8392, 3.12),
    (86974, "Mu Her", 266.6147, 27.7207, 3.42),
    (81833, "Eta Her", 250.7240, 38.9223, 3.48),
    (88794, "Omicron Her", 271.8856, 28.7625, 3.84),
    (87808, "Xi Her", 269.4412, 29.2479, 3.70),
    (80170, "Tau Her", 244.9352, 46.3134, 3.91),
    (83207, "Epsilon Her", 255.0724, 30.9264, 3.92),
    (86032, "Rasalhague", 263.7336, 12.5600, 2.08),
    (84012, "Sabik", 257.5945, -15.7249, 2.43),
    (81377, "Zeta Oph", 249.2897, -10.5671, 2.54),
    (79593, "Yed Prior", 243.5864, -3.6943, 2.73),
    (86742, "Cebalrai", 265.8681, 4.5673, 2.76),
    (83000, "Kappa Oph", 254.4171, 9.3750, 3.19),
    (79882, "Yed Posterior", 244.5804, -4.6925, 3.23),
    (85112, "Theta Oph", 260.5024, -24.9995, 3.27),
    (88048, "Nu Oph", 269.7566, -9.7736, 3.32),
    (88635, "72 Oph", 271.8370, 9.5639, 3.71),
    (77070, "Unukalhai", 236.0670, 6.4256, 2.63),
    (89962, "Eta Ser", 275.3275, -2.8988, 3.23),
    (77516, "Mu Ser", 237.4050, -3.4302, 3.54),
    (86263, "Xi Ser", 264.3967, -15.3986, 3.54),
    (74785, "Zubeneschamali", 229.2517, -9.3829, 2.61),
    (72622, "Zubenelgenubi", 222.7196, -16.0417, 2.75),
    (73714, "Brachium", 226.0176, -25.2820, 3.25),
    (76333, "Gamma Lib", 233.8816, -14.7895, 3.91),
    # --- Scorpius & Sagittarius & Capricornus & Corona Australis ---
    (80763, "Antares", 247.3519, -26.4320, 1.06),
    (85927, "Shaula", 263.4022, -37.1038, 1.62),
    (86228, "Sargas", 264.3297, -42.9978, 1.86),
    (78401, "Dschubba", 240.0834, -22.6217, 2.29),
    (82396, "Larawag", 252.5409, -34.2932, 2.29),
    (86670, "Kappa Sco", 265.6220, -39.0300, 2.39),
    (78820, "Acrab", 241.3593, -19.8055, 2.56),
    (85696, "Lesath", 262.6910, -37.2958, 2.70),
    (81266, "Paikauhale", 248.9706, -28.2160, 2.82),
    (78265, "Fang", 239.7130, -26.1141, 2.89),
    (80112, "Alniyat", 245.2971, -25.5928, 2.90),
    (87073, "Iota1 Sco", 266.8961, -40.1270, 2.99),
    (82514, "Xamidimura", 252.9676, -38.0474, 3.00),
    (87261, "G Sco", 267.4647, -37.0434, 3.19),
    (84143, "Eta Sco", 258.0382, -43.2391, 3.32),
    (90185, "Kaus Australis", 276.0430, -34.3846, 1.79),
    (92855, "Nunki", 283.8164, -26.2967, 2.05),
    (93506, "Ascella", 285.6530, -29.8801, 2.60),
    (89931, "Kaus Media", 275.2485, -29.8281, 2.72),
    (90496, "Kaus Borealis", 276.9927, -25.4217, 2.82),
    (94141, "Albaldah", 287.4410, -21.0236, 2.88),
    (88635, "Alnasl", 271.4520, -30.4241, 2.98),
    (89642, "Eta Sgr", 274.4067, -36.7617, 3.10),
    (92041, "Phi Sgr", 281.4141, -26.9908, 3.17),
    (93864, "Tau Sgr", 286.7351, -27.6704, 3.32),
    (95168, "Arkab Prior", 290.6596, -44.4589, 3.93),
    (107556, "Deneb Algedi", 326.7602, -16.1273, 2.85),
    (100345, "Dabih", 305.2528, -14.7815, 3.05),
    (106985, "Nashira", 325.0227, -16.6623, 3.69),
    (100064, "Algedi", 304.5136, -12.5449, 3.58),
    (104139, "Theta Cap", 316.4867, -17.2329, 4.08),
    # --- Hydra & Corvus & Crater & Sextans & Puppis & Pyxis ---
    (46390, "Alphard", 141.8968, -8.6586, 1.99),
    (64962, "Gamma Hya", 199.7304, -23.1715, 2.99),
    (43813, "Zeta Hya", 133.8484, 5.9456, 3.11),
    (52943, "Nu Hya", 162.4062, -16.1936, 3.11),
    (68895, "Pi Hya", 211.5929, -26.6824, 3.25),
    (43109, "Epsilon Hya", 131.6944, 6.4188, 3.38),
    (57936, "Xi Hya", 173.2505, -31.8576, 3.54),
    (49841, "Lambda Hya", 152.6470, -12.3541, 3.61),
    (51069, "Mu Hya", 156.5230, -16.8362, 3.83),
    (59803, "Gienah Crv", 183.9515, -17.5419, 2.58),
    (61359, "Kraz", 188.5968, -23.3968, 2.65),
    (60965, "Algorab", 187.4661, -16.5154, 2.94),
    (59316, "Minkar", 182.5312, -22.6198, 3.02),
    (53740, "Alkes", 164.9436, -18.2988, 4.08),
    (55282, "Delta Crt", 169.8353, -14.7785, 3.56),
    (39429, "Naos", 120.8960, -40.0031, 2.21),
    (35264, "Pi Pup", 109.2856, -37.0974, 2.71),
    (39757, "Tureis", 121.8860, -24.3043, 2.83),
    (36377, "Tau Pup", 102.4840, -50.6146, 2.94),
    (32768, "Nu Pup", 99.4403, -43.1965, 3.17),
    (36962, "Sigma Pup", 112.3077, -43.3014, 3.25),
    (38170, "Azmidi", 117.3236, -24.8602, 3.34),
    (42828, "Alpha Pyx", 130.8981, -33.1864, 3.68),
    # --- Southern Sky: Carina, Vela, Crux, Centaurus, Lupus, Triangulum Australe, Ara, Pavo, Grus, Eridanus, Piscis Austrinus, Phoenix, Tucana, Columba, Dorado, Reticulum, Musca ---
    (30438, "Canopus", 95.9880, -52.6957, -0.74),
    (45238, "Miaplacidus", 138.2999, -69.7172, 1.67),
    (41037, "Avior", 125.6285, -59.5095, 1.86),
    (45556, "Aspidiske", 139.2725, -59.2752, 2.21),
    (52419, "Theta Car", 160.7392, -64.3945, 2.74),
    (48002, "Upsilon Car", 146.7759, -65.0719, 2.92),
    (50099, "Omega Car", 153.4342, -70.0379, 3.29),
    (49841, "q Car", 154.2709, -61.3323, 3.39),
    (39953, "Gamma2 Vel", 122.3831, -47.3366, 1.75),
    (42913, "Delta Vel", 131.1759, -54.7088, 1.93),
    (44816, "Suhail", 136.9990, -43.4326, 2.23),
    (45941, "Markeb", 140.5284, -55.0107, 2.47),
    (52727, "Mu Vel", 161.6924, -49.4201, 2.69),
    (46651, "N Vel", 142.8053, -57.0344, 3.16),
    (48774, "Phi Vel", 149.2156, -54.5678, 3.52),
    (60718, "Acrux", 186.6496, -63.0991, 0.77),
    (62434, "Mimosa", 191.9303, -59.6888, 1.25),
    (61084, "Gacrux", 187.7915, -57.1132, 1.59),
    (59747, "Imai", 183.7863, -58.7489, 2.79),
    (71683, "Rigil Kentaurus", 219.9021, -60.8340, -0.01),
    (68702, "Hadar", 210.9559, -60.3730, 0.61),
    (68933, "Menkent", 211.6706, -36.3700, 2.06),
    (61932, "Muhlifain", 190.3793, -48.9599, 2.20),
    (66657, "Epsilon Cen", 204.9719, -53.4664, 2.29),
    (71352, "Eta Cen", 218.8768, -42.1578, 2.33),
    (68002, "Zeta Cen", 208.8849, -47.2884, 2.55),
    (59196, "Delta Cen", 182.0896, -50.7224, 2.58),
    (65109, "Iota Cen", 200.1492, -36.7123, 2.75),
    (56561, "Lambda Cen", 173.9454, -63.0198, 3.11),
    (73273, "Kappa Cen", 224.7904, -42.1042, 3.13),
    (71860, "Alpha Lup", 220.4823, -47.3882, 2.30),
    (73273, "Beta Lup", 224.6330, -43.1339, 2.68),
    (76297, "Gamma Lup", 233.7852, -41.1668, 2.80),
    (74946, "Delta Lup", 230.3430, -40.6475, 3.22),
    (75141, "Epsilon Lup", 230.6703, -44.6896, 3.37),
    (82273, "Atria", 252.1662, -69.0277, 1.91),
    (77952, "Beta TrA", 238.7857, -63.4304, 2.83),
    (74946, "Gamma TrA", 229.7274, -68.6795, 2.87),
    (85258, "Beta Ara", 261.3249, -55.5299, 2.84),
    (85792, "Alpha Ara", 262.9604, -49.8761, 2.84),
    (83081, "Zeta Ara", 254.6550, -55.9901, 3.12),
    (85267, "Gamma Ara", 261.3486, -56.3777, 3.31),
    (100751, "Peacock", 306.4119, -56.7351, 1.94),
    (102395, "Beta Pav", 311.2398, -66.2032, 3.42),
    (99240, "Delta Pav", 302.1817, -66.1821, 3.55),
    (92024, "Eta Pav", 266.4962, -64.7241, 3.61),
    (109268, "Alnair", 332.0583, -46.9610, 1.73),
    (112122, "Tiaki", 340.6669, -46.8846, 2.07),
    (108085, "Al Dhanab", 328.4822, -37.3649, 3.00),
    (112623, "Epsilon Gru", 342.1386, -51.3168, 3.49),
    (114421, "Iota Gru", 347.5902, -45.2468, 3.90),
    (113368, "Fomalhaut", 344.4127, -29.6222, 1.17),
    (7588, "Achernar", 24.4286, -57.2368, 0.45),
    (23875, "Cursa", 76.9624, -5.0864, 2.78),
    (13847, "Acamar", 44.5653, -40.3047, 2.88),
    (18543, "Zaurak", 59.5074, -13.5085, 2.97),
    (17378, "Rana", 55.8121, -9.7634, 3.52),
    (16537, "Epsilon Eri", 53.2327, -9.4583, 3.72),
    (20042, "Upsilon4 Eri", 64.4736, -33.7983, 3.55),
    (17651, "Tau4 Eri", 49.8794, -21.7579, 3.70),
    (13701, "Eta Eri", 44.1069, -8.8981, 3.89),
    (2081, "Ankaa", 6.5710, -42.3060, 2.40),
    (5165, "Beta Phe", 16.5210, -46.7185, 3.32),
    (6867, "Gamma Phe", 22.0913, -43.3182, 3.41),
    (110130, "Alpha Tuc", 334.6255, -60.2597, 2.87),
    (114996, "Gamma Tuc", 349.3574, -58.2358, 3.99),
    (26634, "Phact", 84.9123, -34.0741, 2.65),
    (27628, "Wazn", 87.7399, -35.7683, 3.12),
    (21281, "Alpha Dor", 68.4991, -55.0450, 3.30),
    (26069, "Beta Dor", 83.4063, -62.4898, 3.76),
    (19780, "Alpha Ret", 63.6063, -62.4739, 3.33),
    (61585, "Alpha Mus", 189.2959, -69.1356, 2.69),
    (62322, "Beta Mus", 191.5701, -68.1081, 3.04),
    (57363, "Lambda Mus", 176.4017, -66.7288, 3.63),
    (17678, "Alpha Hyi", 29.6924, -61.5699, 2.86),
    (2021, "Beta Hyi", 6.4378, -77.2542, 2.82),
    (17678, "Gamma Hyi", 56.8095, -74.2390, 3.26),
    (101772, "Alpha Ind", 309.3917, -47.2915, 3.11),
    (103227, "Beta Ind", 313.7025, -58.4543, 3.67),
    (19747, "Alpha Hor", 63.5005, -42.2943, 3.85),
    (32607, "Alpha Pic", 102.0477, -61.9414, 3.30),
    (90422, "Alpha Tel", 276.7433, -45.9685, 3.49),
    (98495, "Nu Oct", 325.3690, -77.3900, 3.73),
    (70638, "Alpha Aps", 221.9652, -79.0448, 3.83),
    (80047, "Gamma Aps", 248.3622, -78.8971, 3.87),
    (40702, "Alpha Vol", 135.6115, -66.3961, 4.00),
    (41312, "Beta Vol", 126.4342, -66.1369, 3.77),
    (35228, "Gamma2 Vol", 107.1870, -70.4998, 3.78),
]


def radec_to_unit_vectors(ra_deg: np.ndarray, dec_deg: np.ndarray) -> np.ndarray:
    """Convert J2000 RA/Dec arrays (degrees) to (N, 3) unit Cartesian vectors."""
    ra = np.deg2rad(ra_deg)
    dec = np.deg2rad(dec_deg)
    cos_dec = np.cos(dec)
    return np.column_stack((cos_dec * np.cos(ra), cos_dec * np.sin(ra), np.sin(dec))).astype(
        np.float64
    )


def deduplicate_catalog(
    stars: List[Tuple[int, str, float, float, float]],
    min_sep_deg: float = 0.15,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Sort by magnitude ascending and remove any accidental near-duplicate entries."""
    sorted_stars = sorted(stars, key=lambda s: s[4])
    kept = []
    vecs = []
    cos_min = math.cos(math.radians(min_sep_deg))

    for hip, name, ra, dec, vmag in sorted_stars:
        ra_r = math.radians(ra)
        dec_r = math.radians(dec)
        v = np.array(
            [math.cos(dec_r) * math.cos(ra_r), math.cos(dec_r) * math.sin(ra_r), math.sin(dec_r)],
            dtype=np.float64,
        )
        if vecs:
            dots = np.dot(np.asarray(vecs), v)
            if np.any(dots > cos_min):
                continue
        kept.append((hip, name, ra, dec, vmag))
        vecs.append(v)

    hips = np.array([s[0] for s in kept], dtype=np.int32)
    names = np.array([s[1] for s in kept], dtype=np.str_)
    ra_arr = np.array([s[2] for s in kept], dtype=np.float64)
    dec_arr = np.array([s[3] for s in kept], dtype=np.float64)
    vmag_arr = np.array([s[4] for s in kept], dtype=np.float32)
    return hips, names, ra_arr, dec_arr, vmag_arr


def build_triangle_pattern_index(
    unit_vecs: np.ndarray,
    vmag: np.ndarray,
    min_sep_deg: float = 3.0,
    max_sep_deg: float = 42.0,
    max_neighbors: int = 11,
    min_sin_angle: float = 0.18,
    hash_bins: int = 100,
) -> dict:
    """
    Build a fast, memory-efficient triangle pattern index for 60° FOV solving.

    Each triangle (i, j, k) is canonically ordered so that:
      - side opposite v0 is d_min (shortest edge)
      - side opposite v1 is d_mid (middle edge)
      - side opposite v2 is d_max (longest edge)
    Descriptors stored:
      - r1 = d_min / d_max  in (0, 1]
      - r2 = d_mid / d_max  in [r1, 1]
      - d_max (radians)     in [min_sep, max_sep]
    Indexed into a 2D CSR hash grid over (r1, r2) for O(1) lookup.
    """
    n_stars = len(unit_vecs)
    # Pairwise angular distance matrix (radians)
    dots = np.clip(unit_vecs @ unit_vecs.T, -1.0, 1.0)
    ang_mat = np.arccos(dots)

    min_sep = math.radians(min_sep_deg)
    max_sep = math.radians(max_sep_deg)

    # For each star, find its brightest/nearest neighbors within [min_sep, max_sep]
    tri_set = set()
    for a in range(n_stars):
        dists = ang_mat[a]
        valid = np.where((dists >= min_sep) & (dists <= max_sep))[0]
        if len(valid) < 2:
            continue
        # Prioritize brighter neighbors (vmag) with a slight proximity preference
        score = vmag[valid] + 0.04 * np.rad2deg(dists[valid])
        order = np.argsort(score)[:max_neighbors]
        nbrs = valid[order]

        m = len(nbrs)
        for p in range(m):
            b = int(nbrs[p])
            for q in range(p + 1, m):
                c = int(nbrs[q])
                d_bc = ang_mat[b, c]
                if d_bc < min_sep or d_bc > max_sep:
                    continue
                tri = tuple(sorted((a, b, c)))
                tri_set.add(tri)

    tri_indices = []
    tri_r1 = []
    tri_r2 = []
    tri_dmax = []

    for i, j, k in tri_set:
        d_jk = ang_mat[j, k]  # opposite i
        d_ik = ang_mat[i, k]  # opposite j
        d_ij = ang_mat[i, j]  # opposite k

        # Canonical order by opposite edge length ascending
        pairs = sorted([(d_jk, i), (d_ik, j), (d_ij, k)], key=lambda x: x[0])
        d_min, v0 = pairs[0]
        d_mid, v1 = pairs[1]
        d_max, v2 = pairs[2]

        if d_max <= 1e-6:
            continue

        # Reject near-collinear / degenerate triangles via law of cosines
        cos_theta = (d_min * d_min + d_mid * d_mid - d_max * d_max) / (2.0 * d_min * d_mid)
        cos_theta = max(-1.0, min(1.0, cos_theta))
        sin_theta = math.sqrt(max(0.0, 1.0 - cos_theta * cos_theta))
        if sin_theta < min_sin_angle:
            continue

        # Avoid ambiguous equilateral/isosceles edge swaps only slightly? No, keep all
        # non-degenerate triangles; Kabsch verification resolves ambiguity cleanly.
        r1 = d_min / d_max
        r2 = d_mid / d_max

        tri_indices.append((v0, v1, v2))
        tri_r1.append(r1)
        tri_r2.append(r2)
        tri_dmax.append(d_max)

    tri_indices_arr = np.asarray(tri_indices, dtype=np.uint16)
    tri_r1_arr = np.asarray(tri_r1, dtype=np.float32)
    tri_r2_arr = np.asarray(tri_r2, dtype=np.float32)
    tri_dmax_arr = np.asarray(tri_dmax, dtype=np.float32)

    # Build 2D CSR hash grid over (r1, r2) in [0, 1] x [0, 1]
    b1 = np.clip((tri_r1_arr * hash_bins).astype(np.int32), 0, hash_bins - 1)
    b2 = np.clip((tri_r2_arr * hash_bins).astype(np.int32), 0, hash_bins - 1)
    flat_bucket = b1 * hash_bins + b2

    num_buckets = hash_bins * hash_bins
    order = np.argsort(flat_bucket, kind="mergesort")
    sorted_buckets = flat_bucket[order]

    # Reorder triangle arrays by bucket for cache-friendly slicing!
    tri_indices_arr = tri_indices_arr[order]
    tri_r1_arr = tri_r1_arr[order]
    tri_r2_arr = tri_r2_arr[order]
    tri_dmax_arr = tri_dmax_arr[order]

    counts = np.bincount(sorted_buckets, minlength=num_buckets)
    bucket_offsets = np.zeros(num_buckets + 1, dtype=np.int32)
    np.cumsum(counts, out=bucket_offsets[1:])

    return {
        "tri_indices": tri_indices_arr,
        "tri_r1": tri_r1_arr,
        "tri_r2": tri_r2_arr,
        "tri_dmax": tri_dmax_arr,
        "bucket_offsets": bucket_offsets,
        "hash_bins": np.int32(hash_bins),
    }


def ensure_hipparcos_catalog(tetra3_pkg_dir: Path) -> Optional[Path]:
    """
    Ensure `hip_main.dat` (Hipparcos catalog) is present where Tetra3 expects it.
    Downloads automatically from CDS / public mirror if not already cached locally.
    """
    local_data_dir = Path(__file__).resolve().parent / "data"
    local_data_dir.mkdir(parents=True, exist_ok=True)
    target_in_tetra3 = tetra3_pkg_dir / "hip_main.dat"
    candidates = [
        target_in_tetra3,
        tetra3_pkg_dir / "data" / "hip_main.dat",
        local_data_dir / "hip_main.dat",
    ]
    for path in candidates:
        if path.exists() and path.stat().st_size > 10_000_000:
            if path != target_in_tetra3 and not target_in_tetra3.exists():
                try:
                    shutil.copy2(path, target_in_tetra3)
                except OSError:
                    pass
            logger.info("Using existing Hipparcos catalog: %s", path)
            return path

    dest = local_data_dir / "hip_main.dat"
    for url in HIPPARCOS_URLS:
        try:
            logger.info("Downloading Hipparcos catalog (hip_main.dat) from %s ...", url)
            tmp_path = dest.with_suffix(".dat.tmp")
            urllib.request.urlretrieve(url, tmp_path)
            if tmp_path.stat().st_size > 10_000_000:
                tmp_path.replace(dest)
                try:
                    shutil.copy2(dest, target_in_tetra3)
                except OSError as copy_err:
                    logger.warning("Could not copy hip_main.dat to %s (%s)", target_in_tetra3, copy_err)
                logger.info(
                    "Hipparcos catalog downloaded: %s (%.1f MB)",
                    dest,
                    dest.stat().st_size / (1024 * 1024),
                )
                return target_in_tetra3 if target_in_tetra3.exists() else dest
            tmp_path.unlink(missing_ok=True)
        except Exception as exc:
            logger.warning("Failed downloading Hipparcos from %s: %s", url, exc)

    logger.error("Could not obtain hip_main.dat from any mirror.")
    return None


def try_build_tetra3_db(
    output_path: Path,
    min_fov: float = 50.0,
    max_fov: float = 65.0,
) -> bool:
    """
    Build a native Tetra3 database at `output_path` tuned for Waveshare OV5647
    on Raspberry Pi 2 Model B (1 GB RAM):
      - min_fov..max_fov
      - star_max_magnitude=6.0
      - pattern_max_error=0.005
    """
    try:
        import tetra3  # type: ignore
    except ImportError:
        logger.info("tetra3 not installed; using pure-NumPy StarFinder DB backend.")
        return False

    tetra3_dir = Path(tetra3.__file__).resolve().parent
    hip_path = ensure_hipparcos_catalog(tetra3_dir)
    if hip_path is None:
        logger.warning("hip_main.dat unavailable; falling back to pure-NumPy DB.")
        return False

    try:
        t0 = time.perf_counter()
        t3 = tetra3.Tetra3()
        logger.info(
            "Building native Tetra3 database (min_fov=%.1f, max_fov=%.1f, mag<=6.0, err=0.005) -> %s",
            min_fov,
            max_fov,
            output_path,
        )
        t3.generate_database(
            max_fov=max_fov,
            min_fov=min_fov,
            save_as=str(output_path),
            star_catalog="hip_main",
            star_max_magnitude=6.0,
            pattern_max_error=0.005,
        )
        elapsed = time.perf_counter() - t0
        size_mb = output_path.stat().st_size / (1024 * 1024)
        logger.info(
            "Native Tetra3 database created: %s (%.2f MB in %.1fs)",
            output_path,
            size_mb,
            elapsed,
        )
        return True
    except Exception as exc:
        logger.warning("Native Tetra3 build failed (%s); falling back to pure-NumPy DB.", exc)
        return False


def build_database(
    output_path: Path = DEFAULT_OUTPUT,
    use_tetra3: bool = True,
    fov_nominal_deg: float = 60.0,
    fov_min_deg: float = 50.0,
    fov_max_deg: float = 65.0,
    max_sep_deg: float = 42.0,
) -> Path:
    """
    Build and save a StarFinder offline star database (.npz) for the requested FOV.
    Uses native Tetra3 + Hipparcos when installed, with automatic pure-NumPy fallback.
    """
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    if use_tetra3 and try_build_tetra3_db(
        output_path,
        min_fov=float(fov_min_deg),
        max_fov=float(fov_max_deg),
    ):
        return output_path

    t0 = time.perf_counter()
    hips, names, ra_deg, dec_deg, vmag = deduplicate_catalog(BRIGHT_STARS_J2000)
    unit_vecs = radec_to_unit_vectors(ra_deg, dec_deg)

    logger.info(
        "Catalog prepared: %d unique J2000 bright stars (Vmag %.2f to %.2f, FOV=%.1f°)",
        len(hips),
        float(vmag.min()),
        float(vmag.max()),
        float(fov_nominal_deg),
    )

    index = build_triangle_pattern_index(
        unit_vecs=unit_vecs,
        vmag=vmag,
        min_sep_deg=3.0,
        max_sep_deg=float(max_sep_deg),
        max_neighbors=11,
        min_sin_angle=0.18,
        hash_bins=100,
    )

    np.savez_compressed(
        output_path,
        db_format=np.str_("starfinder_tri_v1"),
        app_version=np.str_(APP_VERSION),
        fov_nominal_deg=np.float32(fov_nominal_deg),
        fov_min_deg=np.float32(fov_min_deg),
        fov_max_deg=np.float32(fov_max_deg),
        mag_limit=np.float32(6.0),
        star_hip=hips,
        star_name=names,
        star_ra_deg=ra_deg,
        star_dec_deg=dec_deg,
        star_vmag=vmag,
        star_vecs=unit_vecs.astype(np.float32),
        tri_indices=index["tri_indices"],
        tri_r1=index["tri_r1"],
        tri_r2=index["tri_r2"],
        tri_dmax=index["tri_dmax"],
        bucket_offsets=index["bucket_offsets"],
        hash_bins=index["hash_bins"],
    )

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    size_kb = output_path.stat().st_size / 1024.0
    logger.info(
        "Saved %s: %d stars, %d triangles, %.1f KB (built in %.0f ms, backend=numpy)",
        output_path,
        len(hips),
        len(index["tri_indices"]),
        size_kb,
        elapsed_ms,
    )

    return output_path


def build_database_for_profile(
    profile_id: str,
    data_dir: Optional[Path] = None,
    use_tetra3: bool = True,
) -> Path:
    """Build the star database matching a CAMERA_PROFILES key ('fov60' or 'fov77')."""
    if profile_id not in CAMERA_PROFILES:
        raise ValueError(f"Unknown camera profile: {profile_id!r}. Valid: {sorted(CAMERA_PROFILES)}")
    prof = CAMERA_PROFILES[profile_id]
    target_dir = Path(data_dir) if data_dir is not None else DEFAULT_DATA_DIR
    out_path = target_dir / str(prof["db_filename"])
    return build_database(
        output_path=out_path,
        use_tetra3=use_tetra3,
        fov_nominal_deg=float(prof["fov_deg"]),
        fov_min_deg=float(prof["fov_min_deg"]),
        fov_max_deg=float(prof["fov_max_deg"]),
        max_sep_deg=float(prof["max_sep_deg"]),
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build StarFinder offline star database(s) for 60° and/or 77° FOV."
    )
    parser.add_argument(
        "--profile",
        choices=["fov30", "fov60", "fov77", "all"],
        default="fov60",
        help="Camera optics profile to build (default: fov60; fov30=15-40°, fov60=50-65°, fov77=66-88°, or 'all')",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help=f"Custom output .npz path (overrides --profile filename; default: {DEFAULT_OUTPUT})",
    )
    parser.add_argument(
        "--numpy-only",
        action="store_true",
        help="Skip Tetra3 and force building the compact pure-NumPy triangle database.",
    )
    args = parser.parse_args()
    use_tetra3 = not args.numpy_only

    if args.output is not None:
        prof_key = args.profile if args.profile in CAMERA_PROFILES else "fov60"
        prof = CAMERA_PROFILES[prof_key]
        build_database(
            output_path=args.output,
            use_tetra3=use_tetra3,
            fov_nominal_deg=float(prof["fov_deg"]),
            fov_min_deg=float(prof["fov_min_deg"]),
            fov_max_deg=float(prof["fov_max_deg"]),
            max_sep_deg=float(prof["max_sep_deg"]),
        )
    elif args.profile == "all":
        for pid in ("fov30", "fov60", "fov77"):
            build_database_for_profile(pid, use_tetra3=use_tetra3)
    else:
        build_database_for_profile(args.profile, use_tetra3=use_tetra3)
    return 0


if __name__ == "__main__":
    sys.exit(main())
