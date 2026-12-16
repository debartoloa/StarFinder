#!/usr/bin/env python3
"""
StarFinder — Offline Sky Context (IAU Constellations, Field Catalog Projection & Asterisms)

Given a solved attitude (RA, Dec, Roll, FOV) and frame size (width, height), computes:
  1. IAU constellation name in Italian + 3-letter IAU abbreviation for the boresight.
  2. Catalog objects (110 Messier, 20 NGC/Caldwell, 16 bright alignment stars, Solar System planets + Moon)
     projected inside the image FOV with pixel coordinates (px_x, px_y), normalized coordinates, and
     angular separation from optical center.
  3. Closest known object to the optical center (`center_object`).
  4. Constellation stick-figure asterism line segments clipped/projected onto the frame for Live Overlay.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from plate_solver import angular_separation_deg, radec_roll_to_matrix, radec_to_unit_vector

# ---------------------------------------------------------------------------
# All 88 IAU Constellations: 3-letter abbreviation -> (Italian Name, Anchor RA deg, Anchor Dec deg)
# ---------------------------------------------------------------------------
IAU_CONSTELLATIONS: Dict[str, Tuple[str, float, float]] = {
    "And": ("Andromeda", 12.0, 38.0),
    "Ant": ("Macchina Pneumatica", 154.0, -32.5),
    "Aps": ("Uccello del Paradiso", 242.0, -75.0),
    "Aqr": ("Acquario", 334.0, -10.0),
    "Aql": ("Aquila", 295.0, 3.0),
    "Ara": ("Altare", 260.0, -54.0),
    "Ari": ("Ariete", 39.0, 21.0),
    "Aur": ("Auriga", 91.0, 42.0),
    "Boo": ("Boote", 218.0, 31.0),
    "Cae": ("Bulino", 70.5, -38.0),
    "Cam": ("Giraffa", 85.0, 70.0),
    "Cnc": ("Cancro", 129.0, 20.0),
    "CVn": ("Cani da Caccia", 197.0, 40.0),
    "CMa": ("Cane Maggiore", 102.0, -22.0),
    "CMi": ("Cane Minore", 114.5, 6.5),
    "Cap": ("Capricorno", 315.0, -18.0),
    "Car": ("Carena", 130.0, -63.0),
    "Cas": ("Cassiopea", 15.0, 62.0),
    "Cen": ("Centauro", 196.0, -47.0),
    "Cep": ("Cefeo", 330.0, 71.0),
    "Cet": ("Balena", 25.0, -7.0),
    "Cha": ("Camaleonte", 160.0, -79.0),
    "Cir": ("Compasso", 223.0, -63.0),
    "Col": ("Colomba", 88.0, -35.0),
    "Com": ("Chioma di Berenice", 192.0, 23.0),
    "CrA": ("Corona Australe", 281.0, -41.0),
    "CrB": ("Corona Boreale", 237.0, 32.0),
    "Crv": ("Corvo", 186.5, -18.5),
    "Crt": ("Cratere", 171.0, -16.0),
    "Cru": ("Croce del Sud", 186.5, -60.0),
    "Cyg": ("Cigno", 309.0, 44.0),
    "Del": ("Delfino", 310.0, 12.0),
    "Dor": ("Dorado", 78.0, -59.0),
    "Dra": ("Dragone", 227.0, 67.0),
    "Equ": ("Cavallino", 318.0, 8.0),
    "Eri": ("Eridano", 49.0, -28.0),
    "For": ("Fornace", 42.0, -31.5),
    "Gem": ("Gemelli", 106.0, 22.5),
    "Gru": ("Gru", 337.0, -46.0),
    "Her": ("Ercole", 260.0, 27.5),
    "Hor": ("Orologio", 49.0, -53.0),
    "Hya": ("Idra", 174.0, -15.0),
    "Hyi": ("Idra Maschio", 35.0, -70.0),
    "Ind": ("Indiano", 318.0, -59.0),
    "Lac": ("Lucertola", 337.0, 46.0),
    "Leo": ("Leone", 160.0, 15.0),
    "LMi": ("Leone Minore", 153.5, 32.0),
    "Lep": ("Lepre", 83.5, -19.0),
    "Lib": ("Bilancia", 228.0, -15.0),
    "Lup": ("Lupo", 232.0, -42.5),
    "Lyn": ("Lince", 119.0, 47.5),
    "Lyr": ("Lira", 283.0, 36.5),
    "Men": ("Mensa", 81.0, -77.5),
    "Mic": ("Microscopio", 314.0, -36.0),
    "Mon": ("Unicorno", 106.0, 0.0),
    "Mus": ("Mosca", 188.0, -70.0),
    "Nor": ("Regolo", 240.0, -51.5),
    "Oct": ("Ottante", 345.0, -82.0),
    "Oph": ("Ofiuco", 260.0, -8.0),
    "Ori": ("Orione", 83.5, 2.0),
    "Pav": ("Pavone", 294.0, -66.0),
    "Peg": ("Pegaso", 340.0, 19.5),
    "Per": ("Perseo", 47.0, 45.0),
    "Phe": ("Fenice", 14.0, -48.5),
    "Pic": ("Pittore", 85.5, -53.5),
    "Psc": ("Pesci", 7.0, 13.5),
    "PsA": ("Pesce Australe", 334.0, -30.5),
    "Pup": ("Poppa", 114.0, -31.0),
    "Pyx": ("Bussola", 134.0, -27.5),
    "Ret": ("Reticolo", 59.0, -60.0),
    "Sge": ("Freccia", 295.0, 18.5),
    "Sgr": ("Sagittario", 286.0, -28.5),
    "Sco": ("Scorpione", 253.0, -27.0),
    "Scl": ("Scultore", 7.0, -32.0),
    "Sct": ("Scudo", 280.0, -10.0),
    "Ser": ("Serpente", 236.0, 6.0),
    "Sex": ("Sestante", 154.0, -2.5),
    "Tau": ("Toro", 69.0, 16.0),
    "Tel": ("Telescopio", 289.0, -51.0),
    "Tri": ("Triangolo", 32.5, 31.5),
    "TrA": ("Triangolo Australe", 241.0, -65.5),
    "Tuc": ("Tucano", 356.0, -65.5),
    "UMa": ("Orsa Maggiore", 170.0, 56.0),
    "UMi": ("Orsa Minore", 225.0, 77.5),
    "Vel": ("Vele", 143.5, -47.0),
    "Vir": ("Vergine", 201.0, -4.0),
    "Vol": ("Pesce Volante", 117.0, -70.0),
    "Vul": ("Volpetta", 303.0, 24.5),
}

# ---------------------------------------------------------------------------
# StarFinder Catalog (synced 1:1 with pwa-client/js/catalog.js)
# Tuple: (id, short_name, common_name, type, constellation_abbr, ra_deg, dec_deg, mag)
# ---------------------------------------------------------------------------
_CATALOG_RAW: List[Tuple[str, str, str, str, str, float, float, float]] = [
    # 110 Messier
    ("M1", "M1", "Nebulosa del Granchio", "Resto di Supernova", "Tau", 83.633, 22.015, 8.4),
    ("M2", "M2", "Ammasso dell'Acquario", "Ammasso Globulare", "Aqr", 323.363, -0.823, 6.5),
    ("M3", "M3", "Ammasso dei Cani da Caccia", "Ammasso Globulare", "CVn", 205.548, 28.377, 6.2),
    ("M4", "M4", "Ammasso dello Scorpione", "Ammasso Globulare", "Sco", 245.897, -26.526, 5.6),
    ("M5", "M5", "Ammasso del Serpente", "Ammasso Globulare", "Ser", 229.638, 2.081, 5.6),
    ("M6", "M6", "Ammasso della Farfalla", "Ammasso Aperto", "Sco", 265.083, -32.253, 4.2),
    ("M7", "M7", "Ammasso di Tolomeo", "Ammasso Aperto", "Sco", 268.463, -34.793, 3.3),
    ("M8", "M8", "Nebulosa Laguna", "Nebulosa", "Sgr", 270.921, -24.387, 6.0),
    ("M9", "M9", "Ammasso di Ofiuco", "Ammasso Globulare", "Oph", 259.799, -18.516, 7.7),
    ("M10", "M10", "Ammasso Globulare M10", "Ammasso Globulare", "Oph", 254.288, -4.100, 6.6),
    ("M11", "M11", "Ammasso dell'Anatra Selvatica", "Ammasso Aperto", "Sct", 282.771, -6.267, 5.8),
    ("M12", "M12", "Ammasso Globulare M12", "Ammasso Globulare", "Oph", 251.809, -1.949, 6.7),
    ("M13", "M13", "Grande Ammasso di Ercole", "Ammasso Globulare", "Her", 250.423, 36.461, 5.8),
    ("M14", "M14", "Ammasso Globulare M14", "Ammasso Globulare", "Oph", 264.400, -3.246, 7.6),
    ("M15", "M15", "Ammasso di Pegaso", "Ammasso Globulare", "Peg", 322.493, 12.167, 6.2),
    ("M16", "M16", "Nebulosa Aquila", "Nebulosa", "Ser", 274.700, -13.807, 6.0),
    ("M17", "M17", "Nebulosa Omega / Cigno", "Nebulosa", "Sgr", 275.196, -16.177, 6.0),
    ("M18", "M18", "Ammasso del Cigno Nero", "Ammasso Aperto", "Sgr", 274.992, -17.102, 7.5),
    ("M19", "M19", "Ammasso Globulare M19", "Ammasso Globulare", "Oph", 255.657, -26.268, 6.8),
    ("M20", "M20", "Nebulosa Trifida", "Nebulosa", "Sgr", 270.675, -23.030, 6.3),
    ("M21", "M21", "Ammasso Aperto M21", "Ammasso Aperto", "Sgr", 271.154, -22.490, 6.5),
    ("M22", "M22", "Grande Ammasso del Sagittario", "Ammasso Globulare", "Sgr", 279.100, -23.905, 5.1),
    ("M23", "M23", "Ammasso Aperto M23", "Ammasso Aperto", "Sgr", 269.267, -18.985, 5.5),
    ("M24", "M24", "Nube Stellare del Sagittario", "Nube Stellare", "Sgr", 274.225, -18.550, 4.6),
    ("M25", "M25", "Ammasso Aperto M25", "Ammasso Aperto", "Sgr", 277.950, -19.117, 4.6),
    ("M26", "M26", "Ammasso dello Scudo", "Ammasso Aperto", "Sct", 281.321, -9.383, 8.0),
    ("M27", "M27", "Nebulosa Manubrio (Dumbbell)", "Nebulosa Planetaria", "Vul", 299.902, 22.721, 7.4),
    ("M28", "M28", "Ammasso Globulare M28", "Ammasso Globulare", "Sgr", 276.137, -24.870, 6.8),
    ("M29", "M29", "Torre di Raffreddamento", "Ammasso Aperto", "Cyg", 305.983, 38.523, 7.1),
    ("M30", "M30", "Ammasso del Capricorno", "Ammasso Globulare", "Cap", 325.092, -23.180, 7.2),
    ("M31", "M31", "Galassia di Andromeda", "Galassia", "And", 10.685, 41.269, 3.4),
    ("M32", "M32", "Satellite di Andromeda M32", "Galassia", "And", 10.674, 40.865, 8.1),
    ("M33", "M33", "Galassia del Triangolo", "Galassia", "Tri", 23.462, 30.660, 5.7),
    ("M34", "M34", "Ammasso a Spirale di Perseo", "Ammasso Aperto", "Per", 40.531, 42.746, 5.5),
    ("M35", "M35", "Ammasso dei Gemelli", "Ammasso Aperto", "Gem", 92.225, 24.333, 5.3),
    ("M36", "M36", "Ammasso Girandola (Auriga)", "Ammasso Aperto", "Aur", 84.075, 34.135, 6.3),
    ("M37", "M37", "Ammasso Sale e Pepe", "Ammasso Aperto", "Aur", 88.075, 32.553, 6.2),
    ("M38", "M38", "Ammasso Stella Marina", "Ammasso Aperto", "Aur", 82.167, 35.855, 7.4),
    ("M39", "M39", "Ammasso del Cigno M39", "Ammasso Aperto", "Cyg", 322.954, 48.433, 4.6),
    ("M40", "M40", "Winnecke 4 (Stella Doppia)", "Stella Doppia", "UMa", 185.552, 58.083, 8.4),
    ("M41", "M41", "Piccolo Alveare", "Ammasso Aperto", "CMa", 101.504, -20.757, 4.5),
    ("M42", "M42", "Grande Nebulosa di Orione", "Nebulosa", "Ori", 83.822, -5.391, 4.0),
    ("M43", "M43", "Nebulosa di De Mairan", "Nebulosa", "Ori", 83.881, -5.267, 9.0),
    ("M44", "M44", "Presepe (Alveare)", "Ammasso Aperto", "Cnc", 130.100, 19.667, 3.7),
    ("M45", "M45", "Pleiadi (Sette Sorelle)", "Ammasso Aperto", "Tau", 56.750, 24.117, 1.6),
    ("M46", "M46", "Ammasso della Poppa M46", "Ammasso Aperto", "Pup", 115.446, -14.810, 6.0),
    ("M47", "M47", "Ammasso della Poppa M47", "Ammasso Aperto", "Pup", 114.150, -14.483, 4.4),
    ("M48", "M48", "Ammasso dell'Idra", "Ammasso Aperto", "Hya", 123.429, -5.750, 5.5),
    ("M49", "M49", "Galassia Ellittica M49", "Galassia", "Vir", 187.445, 8.000, 8.4),
    ("M50", "M50", "Ammasso a Forma di Cuore", "Ammasso Aperto", "Mon", 105.696, -8.338, 5.9),
    ("M51", "M51", "Galassia Vortice (Whirlpool)", "Galassia", "CVn", 202.470, 47.195, 8.4),
    ("M52", "M52", "Ammasso di Cassiopea M52", "Ammasso Aperto", "Cas", 351.200, 61.593, 5.0),
    ("M53", "M53", "Ammasso della Chioma", "Ammasso Globulare", "Com", 198.230, 18.168, 7.6),
    ("M54", "M54", "Ammasso Globulare M54", "Ammasso Globulare", "Sgr", 283.764, -30.480, 7.6),
    ("M55", "M55", "Ammasso Spettro", "Ammasso Globulare", "Sgr", 294.999, -30.965, 6.3),
    ("M56", "M56", "Ammasso della Lira", "Ammasso Globulare", "Lyr", 289.148, 30.183, 8.3),
    ("M57", "M57", "Nebulosa Anello (Ring)", "Nebulosa Planetaria", "Lyr", 283.396, 33.029, 8.8),
    ("M58", "M58", "Galassia della Vergine M58", "Galassia", "Vir", 189.431, 11.818, 9.7),
    ("M59", "M59", "Galassia Ellittica M59", "Galassia", "Vir", 190.509, 11.647, 9.6),
    ("M60", "M60", "Galassia Ellittica M60", "Galassia", "Vir", 190.917, 11.553, 8.8),
    ("M61", "M61", "Galassia Spirale M61", "Galassia", "Vir", 185.479, 4.474, 9.7),
    ("M62", "M62", "Ammasso Globulare M62", "Ammasso Globulare", "Oph", 255.303, -30.114, 6.5),
    ("M63", "M63", "Galassia Girasole", "Galassia", "CVn", 198.955, 42.029, 8.6),
    ("M64", "M64", "Galassia Occhio Nero", "Galassia", "Com", 194.182, 21.683, 8.5),
    ("M65", "M65", "Tripletto del Leone (M65)", "Galassia", "Leo", 169.733, 13.092, 9.3),
    ("M66", "M66", "Tripletto del Leone (M66)", "Galassia", "Leo", 170.063, 12.992, 8.9),
    ("M67", "M67", "Ammasso Cobra Reale", "Ammasso Aperto", "Cnc", 132.825, 11.800, 6.1),
    ("M68", "M68", "Ammasso dell'Idra M68", "Ammasso Globulare", "Hya", 189.867, -26.744, 7.8),
    ("M69", "M69", "Ammasso Globulare M69", "Ammasso Globulare", "Sgr", 277.846, -32.348, 7.6),
    ("M70", "M70", "Ammasso Globulare M70", "Ammasso Globulare", "Sgr", 280.803, -32.292, 7.9),
    ("M71", "M71", "Ammasso della Freccia", "Ammasso Globulare", "Sge", 298.444, 18.779, 8.2),
    ("M72", "M72", "Ammasso Globulare M72", "Ammasso Globulare", "Aqr", 313.365, -12.537, 9.3),
    ("M73", "M73", "Asterismo dell'Acquario", "Asterismo", "Aqr", 314.746, -12.633, 9.0),
    ("M74", "M74", "Galassia Fantasma", "Galassia", "Psc", 24.174, 15.783, 9.4),
    ("M75", "M75", "Ammasso Globulare M75", "Ammasso Globulare", "Sgr", 301.520, -21.922, 8.5),
    ("M76", "M76", "Piccola Nebulosa Manubrio", "Nebulosa Planetaria", "Per", 25.582, 51.575, 10.1),
    ("M77", "M77", "Galassia Calamaro (Cetus A)", "Galassia", "Cet", 40.670, -0.013, 8.9),
    ("M78", "M78", "Nebulosa a Riflessione M78", "Nebulosa", "Ori", 86.692, 0.079, 8.3),
    ("M79", "M79", "Ammasso della Lepre", "Ammasso Globulare", "Lep", 81.046, -24.525, 7.7),
    ("M80", "M80", "Ammasso Globulare M80", "Ammasso Globulare", "Sco", 244.260, -22.976, 7.3),
    ("M81", "M81", "Galassia di Bode", "Galassia", "UMa", 148.888, 69.065, 6.9),
    ("M82", "M82", "Galassia Sigaro", "Galassia", "UMa", 148.968, 69.680, 8.4),
    ("M83", "M83", "Girandola del Sud", "Galassia", "Hya", 204.254, -29.866, 7.5),
    ("M84", "M84", "Galassia della Vergine M84", "Galassia", "Vir", 186.266, 12.887, 9.1),
    ("M85", "M85", "Galassia Lenticolare M85", "Galassia", "Com", 186.350, 18.191, 9.1),
    ("M86", "M86", "Galassia della Vergine M86", "Galassia", "Vir", 186.549, 12.946, 8.9),
    ("M87", "M87", "Virgo A (Buco Nero Supermassiccio)", "Galassia", "Vir", 187.706, 12.391, 8.6),
    ("M88", "M88", "Galassia Spirale M88", "Galassia", "Com", 187.997, 14.420, 9.6),
    ("M89", "M89", "Galassia Ellittica M89", "Galassia", "Vir", 188.916, 12.556, 9.8),
    ("M90", "M90", "Galassia Spirale M90", "Galassia", "Vir", 189.208, 13.163, 9.5),
    ("M91", "M91", "Galassia Spirale Barrata M91", "Galassia", "Com", 188.860, 14.496, 10.2),
    ("M92", "M92", "Ammasso Globulare di Ercole M92", "Ammasso Globulare", "Her", 259.281, 43.136, 6.4),
    ("M93", "M93", "Ammasso della Farfalla (Poppa)", "Ammasso Aperto", "Pup", 116.125, -23.857, 6.0),
    ("M94", "M94", "Galassia Occhio di Gatto", "Galassia", "CVn", 192.721, 41.120, 8.2),
    ("M95", "M95", "Galassia del Leone M95", "Galassia", "Leo", 160.990, 11.704, 9.7),
    ("M96", "M96", "Galassia del Leone M96", "Galassia", "Leo", 161.691, 11.820, 9.2),
    ("M97", "M97", "Nebulosa Gufo (Owl)", "Nebulosa Planetaria", "UMa", 168.699, 55.019, 9.9),
    ("M98", "M98", "Galassia della Chioma M98", "Galassia", "Com", 183.451, 14.900, 10.1),
    ("M99", "M99", "Girandola della Chioma", "Galassia", "Com", 184.707, 14.416, 9.9),
    ("M100", "M100", "Galassia Specchio", "Galassia", "Com", 185.729, 15.822, 9.3),
    ("M101", "M101", "Galassia Girandola (Pinwheel)", "Galassia", "UMa", 210.802, 54.349, 7.9),
    ("M102", "M102", "Galassia Fuso (NGC 5866)", "Galassia", "Dra", 226.623, 55.763, 9.9),
    ("M103", "M103", "Ammasso di Cassiopea M103", "Ammasso Aperto", "Cas", 23.340, 60.658, 7.4),
    ("M104", "M104", "Galassia Sombrero", "Galassia", "Vir", 189.998, -11.623, 8.0),
    ("M105", "M105", "Galassia Ellittica M105", "Galassia", "Leo", 161.957, 12.582, 9.3),
    ("M106", "M106", "Galassia dei Cani da Caccia M106", "Galassia", "CVn", 184.740, 47.304, 8.4),
    ("M107", "M107", "Ammasso Crocifisso", "Ammasso Globulare", "Oph", 248.133, -13.054, 7.9),
    ("M108", "M108", "Galassia Tavola da Surf", "Galassia", "UMa", 167.879, 55.674, 10.0),
    ("M109", "M109", "Galassia Aspirapolvere", "Galassia", "UMa", 179.400, 53.375, 9.8),
    ("M110", "M110", "Satellite di Andromeda M110", "Galassia", "And", 10.092, 41.685, 8.5),
    # 20 NGC / Caldwell
    ("NGC869", "NGC 869", "Doppio Ammasso di Perseo (h)", "Ammasso Aperto", "Per", 34.750, 57.133, 3.7),
    ("NGC884", "NGC 884", "Doppio Ammasso di Perseo (χ)", "Ammasso Aperto", "Per", 35.600, 57.150, 3.8),
    ("NGC7000", "NGC 7000", "Nebulosa Nord America", "Nebulosa", "Cyg", 314.750, 44.333, 4.0),
    ("NGC2244", "NGC 2244", "Nebulosa Rosetta", "Nebulosa", "Mon", 98.100, 4.950, 4.8),
    ("NGC6960", "NGC 6960", "Nebulosa Velo Ovest", "Resto di Supernova", "Cyg", 311.400, 30.717, 7.0),
    ("NGC6992", "NGC 6992", "Nebulosa Velo Est", "Resto di Supernova", "Cyg", 314.100, 31.717, 7.0),
    ("NGC4565", "NGC 4565", "Galassia Ago", "Galassia", "Com", 189.087, 25.987, 9.6),
    ("NGC253", "NGC 253", "Galassia dello Scultore", "Galassia", "Scl", 11.888, -25.288, 7.1),
    ("NGC2392", "NGC 2392", "Nebulosa Eschimese", "Nebulosa Planetaria", "Gem", 112.295, 20.912, 9.2),
    ("NGC457", "NGC 457", "Ammasso Civetta / E.T.", "Ammasso Aperto", "Cas", 19.896, 58.290, 6.4),
    ("NGC7293", "NGC 7293", "Nebulosa Elica (Helix)", "Nebulosa Planetaria", "Aqr", 337.411, -20.837, 7.6),
    ("NGC7662", "NGC 7662", "Palla di Neve Blu", "Nebulosa Planetaria", "And", 351.474, 42.535, 8.3),
    ("NGC6543", "NGC 6543", "Nebulosa Occhio di Gatto", "Nebulosa Planetaria", "Dra", 269.639, 66.633, 8.1),
    ("NGC3242", "NGC 3242", "Fantasma di Giove", "Nebulosa Planetaria", "Hya", 156.192, -18.642, 7.8),
    ("NGC891", "NGC 891", "Galassia Scheggia d'Argento", "Galassia", "And", 35.639, 42.349, 10.0),
    ("NGC6826", "NGC 6826", "Nebulosa Lampeggiante", "Nebulosa Planetaria", "Cyg", 296.201, 50.525, 8.8),
    ("NGC4038", "NGC 4038", "Galassie Antenne", "Galassia", "Crv", 180.471, -18.867, 10.3),
    ("NGC2903", "NGC 2903", "Galassia Spirale del Leone", "Galassia", "Leo", 143.042, 21.501, 8.9),
    ("IC434", "IC 434", "Nebulosa Testa di Cavallo", "Nebulosa", "Ori", 85.250, -2.458, 7.3),
    ("NGC7009", "NGC 7009", "Nebulosa Saturno", "Nebulosa Planetaria", "Aqr", 316.045, -11.363, 8.0),
    # 16 Bright Alignment Stars
    ("HIP11767", "Polaris", "Stella Polare (α UMi)", "Stella", "UMi", 37.9546, 89.2641, 1.98),
    ("HIP91262", "Vega", "Vega (α Lyr)", "Stella", "Lyr", 279.2347, 38.7837, 0.03),
    ("HIP69673", "Arcturus", "Arturo (α Boo)", "Stella", "Boo", 213.9153, 19.1824, -0.05),
    ("HIP32349", "Sirius", "Sirio (α CMa)", "Stella", "CMa", 101.2872, -16.7161, -1.46),
    ("HIP27989", "Betelgeuse", "Betelgeuse (α Ori)", "Stella", "Ori", 88.7929, 7.4071, 0.42),
    ("HIP24436", "Rigel", "Rigel (β Ori)", "Stella", "Ori", 78.6345, -8.2016, 0.13),
    ("HIP24608", "Capella", "Capella (α Aur)", "Stella", "Aur", 79.1723, 45.9980, 0.08),
    ("HIP97649", "Altair", "Altair (α Aql)", "Stella", "Aql", 297.6958, 8.8683, 0.76),
    ("HIP102098", "Deneb", "Deneb (α Cyg)", "Stella", "Cyg", 310.3580, 45.2803, 1.25),
    ("HIP21421", "Aldebaran", "Aldebaran (α Tau)", "Stella", "Tau", 68.9802, 16.5093, 0.86),
    ("HIP80763", "Antares", "Antares (α Sco)", "Stella", "Sco", 247.3519, -26.4320, 0.96),
    ("HIP65474", "Spica", "Spica (α Vir)", "Stella", "Vir", 201.2983, -11.1613, 0.97),
    ("HIP49669", "Regulus", "Regolo (α Leo)", "Stella", "Leo", 152.0929, 11.9672, 1.35),
    ("HIP37279", "Procyon", "Procione (α CMi)", "Stella", "CMi", 114.8255, 5.2250, 0.34),
    ("HIP37826", "Pollux", "Polluce (β Gem)", "Stella", "Gem", 116.3290, 28.0262, 1.14),
    ("HIP54061", "Dubhe", "Dubhe (α UMa)", "Stella", "UMa", 165.9319, 61.7510, 1.79),
]

# ---------------------------------------------------------------------------
# Major Constellation Asterism Stick Figures (pairs of (RA_deg, Dec_deg))
# ---------------------------------------------------------------------------
_ASTERISM_STARS: Dict[str, Tuple[float, float]] = {
    # Orion
    "Betelgeuse": (88.793, 7.407), "Bellatrix": (81.283, 6.350),
    "Mintaka": (83.002, -0.299), "Alnilam": (84.053, -1.202), "Alnitak": (85.190, -1.943),
    "Saiph": (86.939, -9.670), "Rigel": (78.634, -8.202), "Meissa": (83.784, 9.934),
    # Ursa Major (Big Dipper)
    "Dubhe": (165.932, 61.751), "Merak": (165.460, 56.382), "Phecda": (178.458, 53.695),
    "Megrez": (183.856, 57.033), "Alioth": (193.507, 55.960), "Mizar": (200.981, 54.925),
    "Alkaid": (206.885, 49.313),
    # Ursa Minor (Little Dipper)
    "Polaris": (37.955, 89.264), "Yildun": (263.054, 86.586), "EpsUMi": (251.493, 82.037),
    "ZetaUMi": (236.015, 77.794), "Kochab": (222.676, 74.156), "Pherkad": (230.182, 71.834),
    "EtaUMi": (244.376, 75.755),
    # Cassiopeia (W)
    "Caph": (2.295, 59.150), "Schedar": (10.127, 56.537), "GammaCas": (14.177, 60.717),
    "Ruchbah": (21.454, 60.235), "Segin": (28.599, 63.670),
    # Cygnus (Northern Cross)
    "Deneb": (310.358, 45.280), "Sadr": (305.557, 40.257), "Albireo": (292.680, 27.960),
    "GienahCyg": (311.553, 33.970), "DeltaCyg": (296.244, 45.131),
    # Lyra
    "Vega": (279.235, 38.784), "EpsLyr": (281.084, 39.670), "ZetaLyr": (281.193, 37.605),
    "Sheliak": (282.520, 33.363), "Sulafat": (284.736, 32.690),
    # Aquila
    "Altair": (297.696, 8.868), "Tarazed": (296.565, 10.613), "Alshain": (298.828, 6.407),
    "DeltaAql": (291.375, 3.115), "ThetaAql": (302.826, -0.821),
    # Pegasus (Great Square)
    "Markab": (346.190, 15.205), "Scheat": (345.944, 28.083),
    "Algenib": (3.309, 15.184), "Alpheratz": (2.097, 29.091),
    # Andromeda
    "Mirach": (17.433, 35.621), "Almach": (30.975, 42.330),
    # Perseus
    "Mirfak": (51.081, 49.861), "Algol": (47.042, 40.956), "EpsPer": (59.463, 40.010),
    "DeltaPer": (55.731, 47.788),
    # Auriga
    "Capella": (79.172, 45.998), "Menkalinan": (89.882, 44.947), "ThetaAur": (89.930, 37.213),
    "Elnath": (81.573, 28.607), "Hassaleh": (74.248, 33.166),
    # Taurus
    "Aldebaran": (68.980, 16.509), "Ain": (67.154, 19.180), "HyadumI": (64.948, 15.628),
    "ZetaTau": (84.411, 21.143),
    # Gemini
    "Castor": (113.650, 31.888), "Pollux": (116.329, 28.026), "Alhena": (99.428, 16.399),
    "Tejat": (95.740, 22.514), "Wasat": (110.031, 21.982),
    # Leo
    "Regulus": (152.093, 11.967), "Algieba": (154.993, 19.841), "Adhafera": (154.173, 23.417),
    "Rasalas": (148.191, 26.007), "Zosma": (168.527, 20.524), "Chertan": (168.560, 15.430),
    "Denebola": (177.265, 14.572),
    # Scorpius
    "Antares": (247.352, -26.432), "Acrab": (241.359, -19.805), "Dschubba": (240.083, -22.622),
    "TauSco": (248.971, -28.216), "EpsSco": (252.541, -34.293), "Sargas": (264.330, -42.998),
    "Shaula": (263.402, -37.104),
    # Canis Major
    "Sirius": (101.287, -16.716), "Mirzam": (95.675, -17.956), "Wezen": (107.098, -26.393),
    "Adhara": (104.656, -28.972), "Aludra": (111.024, -29.303),
    # Bootes
    "Arcturus": (213.915, 19.182), "Izar": (221.247, 27.074), "Seginus": (218.019, 38.308),
    "Nekkar": (225.486, 40.391), "DeltaBoo": (228.876, 33.315), "Muphrid": (208.671, 18.398),
    # Crux
    "Acrux": (186.650, -63.099), "Gacrux": (187.791, -57.113),
    "Mimosa": (191.930, -59.689), "Imai": (183.786, -58.749),
}

_ASTERISM_SEGMENTS: List[Tuple[str, str, str]] = [
    # Ori
    ("Ori", "Betelgeuse", "Bellatrix"), ("Ori", "Betelgeuse", "Alnitak"),
    ("Ori", "Bellatrix", "Mintaka"), ("Ori", "Mintaka", "Alnilam"), ("Ori", "Alnilam", "Alnitak"),
    ("Ori", "Alnitak", "Saiph"), ("Ori", "Mintaka", "Rigel"), ("Ori", "Rigel", "Saiph"),
    ("Ori", "Betelgeuse", "Meissa"), ("Ori", "Bellatrix", "Meissa"),
    # UMa
    ("UMa", "Dubhe", "Merak"), ("UMa", "Merak", "Phecda"), ("UMa", "Phecda", "Megrez"),
    ("UMa", "Megrez", "Dubhe"), ("UMa", "Megrez", "Alioth"), ("UMa", "Alioth", "Mizar"),
    ("UMa", "Mizar", "Alkaid"),
    # UMi
    ("UMi", "Polaris", "Yildun"), ("UMi", "Yildun", "EpsUMi"), ("UMi", "EpsUMi", "ZetaUMi"),
    ("UMi", "ZetaUMi", "Kochab"), ("UMi", "Kochab", "Pherkad"), ("UMi", "Pherkad", "EtaUMi"),
    ("UMi", "EtaUMi", "ZetaUMi"),
    # Cas
    ("Cas", "Caph", "Schedar"), ("Cas", "Schedar", "GammaCas"),
    ("Cas", "GammaCas", "Ruchbah"), ("Cas", "Ruchbah", "Segin"),
    # Cyg
    ("Cyg", "Deneb", "Sadr"), ("Cyg", "Sadr", "Albireo"),
    ("Cyg", "GienahCyg", "Sadr"), ("Cyg", "Sadr", "DeltaCyg"),
    # Lyr
    ("Lyr", "Vega", "EpsLyr"), ("Lyr", "Vega", "ZetaLyr"),
    ("Lyr", "ZetaLyr", "Sheliak"), ("Lyr", "Sheliak", "Sulafat"), ("Lyr", "Sulafat", "ZetaLyr"),
    # Aql
    ("Aql", "Tarazed", "Altair"), ("Aql", "Altair", "Alshain"),
    ("Aql", "Altair", "DeltaAql"), ("Aql", "Alshain", "ThetaAql"),
    # Peg / And
    ("Peg", "Markab", "Scheat"), ("Peg", "Scheat", "Alpheratz"),
    ("Peg", "Alpheratz", "Algenib"), ("Peg", "Algenib", "Markab"),
    ("And", "Alpheratz", "Mirach"), ("And", "Mirach", "Almach"),
    # Per
    ("Per", "Mirfak", "Algol"), ("Per", "Mirfak", "DeltaPer"), ("Per", "DeltaPer", "EpsPer"),
    # Aur
    ("Aur", "Capella", "Menkalinan"), ("Aur", "Menkalinan", "ThetaAur"),
    ("Aur", "ThetaAur", "Elnath"), ("Aur", "Elnath", "Hassaleh"), ("Aur", "Hassaleh", "Capella"),
    # Tau
    ("Tau", "Aldebaran", "HyadumI"), ("Tau", "HyadumI", "Ain"),
    ("Tau", "Aldebaran", "ZetaTau"), ("Tau", "Ain", "Elnath"),
    # Gem
    ("Gem", "Castor", "Pollux"), ("Gem", "Castor", "Tejat"),
    ("Gem", "Pollux", "Wasat"), ("Gem", "Wasat", "Alhena"),
    # Leo
    ("Leo", "Regulus", "Algieba"), ("Leo", "Algieba", "Adhafera"), ("Leo", "Adhafera", "Rasalas"),
    ("Leo", "Algieba", "Zosma"), ("Leo", "Zosma", "Denebola"), ("Leo", "Denebola", "Chertan"),
    ("Leo", "Chertan", "Regulus"), ("Leo", "Zosma", "Chertan"),
    # Sco
    ("Sco", "Acrab", "Dschubba"), ("Sco", "Dschubba", "Antares"), ("Sco", "Antares", "TauSco"),
    ("Sco", "TauSco", "EpsSco"), ("Sco", "EpsSco", "Sargas"), ("Sco", "Sargas", "Shaula"),
    # CMa
    ("CMa", "Mirzam", "Sirius"), ("CMa", "Sirius", "Wezen"),
    ("CMa", "Wezen", "Adhara"), ("CMa", "Wezen", "Aludra"),
    # Boo
    ("Boo", "Arcturus", "Muphrid"), ("Boo", "Arcturus", "Izar"), ("Boo", "Izar", "DeltaBoo"),
    ("Boo", "DeltaBoo", "Nekkar"), ("Boo", "Nekkar", "Seginus"), ("Boo", "Seginus", "Arcturus"),
    # Cru
    ("Cru", "Acrux", "Gacrux"), ("Cru", "Mimosa", "Imai"),
]

# Precompute unit-vector lookup table for fast IAU constellation identification
_CONST_ANCHOR_ABBRS: List[str] = []
_CONST_ANCHOR_VECS_LIST: List[np.ndarray] = []

for _abbr, (_it_name, _ra, _dec) in IAU_CONSTELLATIONS.items():
    _CONST_ANCHOR_ABBRS.append(_abbr)
    _CONST_ANCHOR_VECS_LIST.append(radec_to_unit_vector(_ra, _dec))

for _item in _CATALOG_RAW:
    _abbr = _item[4]
    if _abbr in IAU_CONSTELLATIONS:
        _CONST_ANCHOR_ABBRS.append(_abbr)
        _CONST_ANCHOR_VECS_LIST.append(radec_to_unit_vector(_item[5], _item[6]))

for _seg_abbr, _s1, _s2 in _ASTERISM_SEGMENTS:
    if _seg_abbr in IAU_CONSTELLATIONS:
        for _sname in (_s1, _s2):
            _ra_s, _dec_s = _ASTERISM_STARS[_sname]
            _CONST_ANCHOR_ABBRS.append(_seg_abbr)
            _CONST_ANCHOR_VECS_LIST.append(radec_to_unit_vector(_ra_s, _dec_s))

_CONST_ANCHOR_VECS = np.vstack(_CONST_ANCHOR_VECS_LIST)

# Precompute static catalog unit vectors
_CATALOG_VECS = np.vstack([radec_to_unit_vector(it[5], it[6]) for it in _CATALOG_RAW])

# ---------------------------------------------------------------------------
# Lightweight Solar System & Lunar Ephemeris (Schlyter / Meeus, matches catalog.js)
# ---------------------------------------------------------------------------
_PLANET_ELEMENTS = [
    ("MERCURY", "Mercurio", "Pianeta Mercurio", -0.4, (48.3313, 3.24587e-5), (7.0047, 5.00e-8), (29.1241, 1.01444e-5), 0.387098, (0.205635, 5.59e-10), (168.6562, 4.0923344368)),
    ("VENUS", "Venere", "Pianeta Venere", -4.1, (76.6799, 2.46590e-5), (3.3946, 2.75e-8), (54.8910, 1.38374e-5), 0.723330, (0.006773, -1.302e-9), (48.0052, 1.6021302244)),
    ("MARS", "Marte", "Pianeta Rosso", -0.8, (49.5574, 2.11081e-5), (1.8497, -1.78e-8), (286.5016, 2.92961e-5), 1.523688, (0.093405, 2.516e-9), (18.6021, 0.5240207766)),
    ("JUPITER", "Giove", "Gigante Gassoso", -2.5, (100.4542, 2.76854e-5), (1.3030, -1.557e-7), (273.8777, 1.64505e-5), 5.20256, (0.048498, 4.469e-9), (19.8950, 0.0830853001)),
    ("SATURN", "Saturno", "Pianeta degli Anelli", 0.4, (113.6634, 2.38980e-5), (2.4886, -1.081e-7), (339.3939, 2.97661e-5), 9.55475, (0.055546, -9.499e-9), (316.9670, 0.0334442282)),
    ("URANUS", "Urano", "Gigante di Ghiaccio", 5.7, (74.0005, 1.3978e-5), (0.7733, 1.9e-8), (96.6612, 3.0565e-5), 19.18171, (0.047318, 7.45e-9), (142.5905, 0.011725806)),
    ("NEPTUNE", "Nettuno", "Pianeta Esterno", 7.8, (131.7806, 3.0173e-5), (1.7700, -2.55e-7), (272.8461, -6.027e-6), 30.05826, (0.008606, 2.15e-9), (260.2471, 0.005995147)),
]


def _compute_solar_system_objects(utc_dt: datetime) -> List[Tuple[str, str, str, str, float, float, float]]:
    """Return dynamic (id, short_name, common_name, type, ra_deg, dec_deg, mag) for Moon & 7 planets."""
    jd = utc_dt.timestamp() / 86400.0 + 2440587.5
    d = jd - 2451543.5
    ecl = math.radians(23.4393 - 3.563e-7 * d)

    # Sun geocentric
    w_s = math.radians((282.9404 + 4.70935e-5 * d) % 360.0)
    e_s = 0.016709 - 1.151e-9 * d
    M_s = math.radians((356.0470 + 0.9856002585 * d) % 360.0)
    E_s = M_s + e_s * math.sin(M_s) * (1.0 + e_s * math.cos(M_s))
    xv_s = math.cos(E_s) - e_s
    yv_s = math.sqrt(1.0 - e_s * e_s) * math.sin(E_s)
    v_s = math.atan2(yv_s, xv_s)
    r_s = math.hypot(xv_s, yv_s)
    lonsun = v_s + w_s
    xs = r_s * math.cos(lonsun)
    ys = r_s * math.sin(lonsun)

    out: List[Tuple[str, str, str, str, float, float, float]] = []

    # Moon
    N_m = math.radians((125.1228 - 0.0529538083 * d) % 360.0)
    i_m = math.radians(5.1454)
    w_m = math.radians((318.0634 + 0.1643573223 * d) % 360.0)
    a_m = 60.2666
    e_m = 0.054900
    M_m = math.radians((115.3654 + 13.0649929509 * d) % 360.0)
    E_m = M_m + e_m * math.sin(M_m) * (1.0 + e_m * math.cos(M_m))
    xv_m = a_m * (math.cos(E_m) - e_m)
    yv_m = a_m * (math.sqrt(1.0 - e_m * e_m) * math.sin(E_m))
    v_m = math.atan2(yv_m, xv_m)
    r_m = math.hypot(xv_m, yv_m)
    xh_m = r_m * (math.cos(N_m) * math.cos(v_m + w_m) - math.sin(N_m) * math.sin(v_m + w_m) * math.cos(i_m))
    yh_m = r_m * (math.sin(N_m) * math.cos(v_m + w_m) + math.cos(N_m) * math.sin(v_m + w_m) * math.cos(i_m))
    zh_m = r_m * (math.sin(v_m + w_m) * math.sin(i_m))
    xe_m = xh_m
    ye_m = yh_m * math.cos(ecl) - zh_m * math.sin(ecl)
    ze_m = yh_m * math.sin(ecl) + zh_m * math.cos(ecl)
    ra_m = math.degrees(math.atan2(ye_m, xe_m)) % 360.0
    dec_m = math.degrees(math.atan2(ze_m, math.hypot(xe_m, ye_m)))
    out.append(("MOON", "Luna", "Satellite Naturale", "Luna", ra_m, dec_m, -12.0))

    # Planets
    for pid, short_n, common_n, mag, Np, ip, wp, a, ep, Mp in _PLANET_ELEMENTS:
        N = math.radians((Np[0] + Np[1] * d) % 360.0)
        inc = math.radians(ip[0] + ip[1] * d)
        w = math.radians((wp[0] + wp[1] * d) % 360.0)
        e = ep[0] + ep[1] * d
        M = math.radians((Mp[0] + Mp[1] * d) % 360.0)
        E = M + e * math.sin(M) * (1.0 + e * math.cos(M))
        for _ in range(3):
            E -= (E - e * math.sin(E) - M) / (1.0 - e * math.cos(E))
        xv = a * (math.cos(E) - e)
        yv = a * (math.sqrt(max(0.0, 1.0 - e * e)) * math.sin(E))
        v = math.atan2(yv, xv)
        r = math.hypot(xv, yv)
        xh = r * (math.cos(N) * math.cos(v + w) - math.sin(N) * math.sin(v + w) * math.cos(inc))
        yh = r * (math.sin(N) * math.cos(v + w) + math.cos(N) * math.sin(v + w) * math.cos(inc))
        zh = r * (math.sin(v + w) * math.sin(inc))
        xg = xh + xs
        yg = yh + ys
        zg = zh
        xe = xg
        ye = yg * math.cos(ecl) - zg * math.sin(ecl)
        ze = yg * math.sin(ecl) + zg * math.cos(ecl)
        ra = math.degrees(math.atan2(ye, xe)) % 360.0
        dec = math.degrees(math.atan2(ze, math.hypot(xe, ye)))
        out.append((pid, short_n, common_n, "Pianeta", ra, dec, mag))

    return out


def identify_constellation(ra_deg: float, dec_deg: float) -> Tuple[str, str]:
    """Return (Italian constellation name, IAU 3-letter abbr) for J2000 (RA, Dec)."""
    v = radec_to_unit_vector(ra_deg, dec_deg)
    dots = _CONST_ANCHOR_VECS @ v
    best_idx = int(np.argmax(dots))
    abbr = _CONST_ANCHOR_ABBRS[best_idx]
    return IAU_CONSTELLATIONS[abbr][0], abbr


def _project_point(
    vec: np.ndarray,
    R: np.ndarray,
    width: int,
    height: int,
    f_px: float,
) -> Optional[Tuple[float, float]]:
    vc = R @ vec
    if vc[2] <= 0.12:
        return None
    x = (width * 0.5) + f_px * (float(vc[0]) / float(vc[2]))
    y = (height * 0.5) + f_px * (float(vc[1]) / float(vc[2]))
    return x, y


def compute_field_context(
    ra_deg: float,
    dec_deg: float,
    roll_deg: float,
    fov_deg: float,
    width: int,
    height: int,
    utc_dt: Optional[datetime] = None,
    max_objects: int = 18,
) -> Dict[str, Any]:
    """
    Compute full sky context for a solved frame:
      - constellation (Italian full name) & constellation_abbr (IAU 3-letter)
      - field_objects: catalog objects inside the frame sorted by distance from center
      - center_object: closest object to the optical center (or None)
      - constellation_lines: projected asterism stick-figure segments visible in the frame
    """
    if utc_dt is None:
        utc_dt = datetime.now(timezone.utc)

    const_name, const_abbr = identify_constellation(ra_deg, dec_deg)
    R = radec_roll_to_matrix(ra_deg, dec_deg, roll_deg)
    major_dim = float(max(1, width, height))
    safe_fov = max(5.0, min(140.0, float(fov_deg)))
    f_px = (major_dim * 0.5) / math.tan(math.radians(safe_fov) * 0.5)

    field_objects: List[Dict[str, Any]] = []

    # 1. Static catalog (110 Messier + 20 NGC/Caldwell + 16 Bright Stars)
    v_cam = _CATALOG_VECS @ R.T
    in_front = v_cam[:, 2] > 0.12
    idx_front = np.where(in_front)[0]
    if len(idx_front) > 0:
        vc = v_cam[idx_front]
        xs = (width * 0.5) + f_px * (vc[:, 0] / vc[:, 2])
        ys = (height * 0.5) + f_px * (vc[:, 1] / vc[:, 2])
        inside = (xs >= 0.0) & (xs <= float(width)) & (ys >= 0.0) & (ys <= float(height))
        for local_i in np.where(inside)[0]:
            cat_i = int(idx_front[local_i])
            cid, short_n, common_n, otype, _cabbr, obj_ra, obj_dec, mag = _CATALOG_RAW[cat_i]
            px_x = float(xs[local_i])
            px_y = float(ys[local_i])
            sep = angular_separation_deg(ra_deg, dec_deg, obj_ra, obj_dec)
            display_name = f"{short_n} - {common_n}" if short_n != common_n and not common_n.startswith(short_n) else common_n
            field_objects.append(
                {
                    "id": cid,
                    "name": display_name,
                    "short_name": short_n,
                    "type": otype,
                    "mag": round(float(mag), 1),
                    "ra": round(float(obj_ra), 4),
                    "dec": round(float(obj_dec), 4),
                    "px_x": round(px_x, 1),
                    "px_y": round(px_y, 1),
                    "norm_x": round(px_x / max(1.0, float(width)), 4),
                    "norm_y": round(px_y / max(1.0, float(height)), 4),
                    "sep_deg": round(float(sep), 2),
                }
            )

    # 2. Dynamic Solar System objects (Moon + 7 planets)
    for pid, short_n, common_n, otype, p_ra, p_dec, p_mag in _compute_solar_system_objects(utc_dt):
        pt = _project_point(radec_to_unit_vector(p_ra, p_dec), R, width, height, f_px)
        if pt is None:
            continue
        px_x, px_y = pt
        if 0.0 <= px_x <= float(width) and 0.0 <= px_y <= float(height):
            sep = angular_separation_deg(ra_deg, dec_deg, p_ra, p_dec)
            field_objects.append(
                {
                    "id": pid,
                    "name": f"{short_n} ({common_n})",
                    "short_name": short_n,
                    "type": otype,
                    "mag": round(float(p_mag), 1),
                    "ra": round(float(p_ra), 4),
                    "dec": round(float(p_dec), 4),
                    "px_x": round(px_x, 1),
                    "px_y": round(px_y, 1),
                    "norm_x": round(px_x / max(1.0, float(width)), 4),
                    "norm_y": round(px_y / max(1.0, float(height)), 4),
                    "sep_deg": round(float(sep), 2),
                }
            )

    field_objects.sort(key=lambda o: (o["sep_deg"], o["mag"]))
    field_objects = field_objects[: max(1, int(max_objects))]

    center_object = field_objects[0] if field_objects else None

    # 3. Project constellation stick-figure asterism lines crossing the frame
    projected_asterism_stars: Dict[str, Optional[Tuple[float, float]]] = {}
    constellation_lines: List[Dict[str, Any]] = []
    margin_x = width * 0.35
    margin_y = height * 0.35

    for seg_abbr, s1, s2 in _ASTERISM_SEGMENTS:
        for sname in (s1, s2):
            if sname not in projected_asterism_stars:
                s_ra, s_dec = _ASTERISM_STARS[sname]
                projected_asterism_stars[sname] = _project_point(
                    radec_to_unit_vector(s_ra, s_dec), R, width, height, f_px
                )
        p1 = projected_asterism_stars[s1]
        p2 = projected_asterism_stars[s2]
        if p1 is None or p2 is None:
            continue
        x1, y1 = p1
        x2, y2 = p2
        in1 = (0.0 <= x1 <= width) and (0.0 <= y1 <= height)
        in2 = (0.0 <= x2 <= width) and (0.0 <= y2 <= height)
        if not (in1 or in2):
            continue
        # Skip wildly off-screen endpoints caused by near-horizon gnomonic projection
        if (
            x1 < -margin_x or x1 > width + margin_x or y1 < -margin_y or y1 > height + margin_y
            or x2 < -margin_x or x2 > width + margin_x or y2 < -margin_y or y2 > height + margin_y
        ):
            continue
        constellation_lines.append(
            {
                "constellation": seg_abbr,
                "x1": round(x1 / max(1.0, float(width)), 4),
                "y1": round(y1 / max(1.0, float(height)), 4),
                "x2": round(x2 / max(1.0, float(width)), 4),
                "y2": round(y2 / max(1.0, float(height)), 4),
                "px_x1": round(x1, 1),
                "px_y1": round(y1, 1),
                "px_x2": round(x2, 1),
                "px_y2": round(y2, 1),
            }
        )

    return {
        "constellation": const_name,
        "constellation_abbr": const_abbr,
        "center_object": center_object,
        "field_objects": field_objects,
        "constellation_lines": constellation_lines,
    }
