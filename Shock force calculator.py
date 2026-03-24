#!/usr/bin/env python3
# Shock Force Calculator — formatted CSV report (no external deps)
# - Computes density via 1976 ISA from deployment altitude (ft).
# - Pflanz/Ludtke baseline + optional Doherr corrections.
# - Pretty console, session log CSV, and a per-run REPORT CSV.
# Units: SI throughout (kg, m, s, N), except altitude input in feet.

import math
import os
import csv
import sys
import tempfile
import subprocess
from datetime import datetime

# ---------- Paths ----------
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CSV_FILENAME = "shock_force_runs.csv"
CSV_PATH = os.path.join(BASE_DIR, CSV_FILENAME)

# ---------- Atmosphere (1976 ISA) ----------
def ft_to_m(ft: float) -> float:
    return ft * 0.3048

def m_to_ft(m: float) -> float:
    return m * 3.280839895013123

def mps_to_fts(mps: float) -> float:
    return mps * 3.280839895013123

def kg_to_lb(kg: float) -> float:
    return kg * 2.2046226218487757

def kgm3_to_slugsft3(kgm3: float) -> float:
    # 1 slug = 14.59390294 kg ; 1 m^3 = 35.31466672 ft^3
    return kgm3 / 515.378818

def pa_to_psf(pa: float) -> float:
    # 1 psf = 47.88025898 Pa
    return pa / 47.88025898

def m2_to_ft2(m2: float) -> float:
    return m2 * 10.763910416709722

def n_to_lbf(n: float) -> float:
    return n * 0.224808943870

def density_from_alt_ft(alt_ft: float) -> float:
    """Density [kg/m^3] from geometric altitude (feet) using the 1976 U.S. Standard Atmosphere."""
    h = ft_to_m(alt_ft)  # meters
    hb = [0.0, 11000.0, 20000.0, 32000.0, 47000.0, 51000.0, 71000.0, 84852.0]
    L  = [-0.0065, 0.0,     0.0010,  0.0028,  0.0,     -0.0028, -0.0020]
    g0, R = 9.80665, 287.05287
    T0, P0 = 288.15, 101325.0

    Tb = [T0]; Pb = [P0]
    for i in range(len(L)):
        h1, h2 = hb[i], hb[i+1]
        Ti, Pi, Li = Tb[i], Pb[i], L[i]
        if Li == 0.0:
            P2, T2 = Pi * math.exp(-g0*(h2-h1)/(R*Ti)), Ti
        else:
            T2 = Ti + Li*(h2-h1)
            P2 = Pi * (T2/Ti) ** (-g0/(Li*R))
        Tb.append(T2); Pb.append(P2)

    if h < hb[0]: h = hb[0]
    if h > hb[-1]: h = hb[-1] - 1e-6
    i = next(j for j in range(len(L)) if hb[j] <= h < hb[j+1])

    Li, Ti, Pi, h1 = L[i], Tb[i], Pb[i], hb[i]
    if Li == 0.0:
        P, T = Pi * math.exp(-g0*(h-h1)/(R*Ti)), Ti
    else:
        T = Ti + Li*(h-h1)
        P = Pi * (T/Ti) ** (-g0/(Li*R))
    return P/(R*T)

# ---------- Helpers ----------
def ask_float(prompt, default=None, allow_blank=False):
    while True:
        s = input(prompt).strip()
        if s == "" and allow_blank:
            return None
        if s == "" and default is not None:
            return float(default)
        try:
            return float(s)
        except ValueError:
            print("  Please enter a number.")

def ask_choice(prompt, choices, default=None):
    ch_keys = "/".join(choices)
    while True:
        s = input(f"{prompt} [{ch_keys}]" + (f" (default {default})" if default else "") + ": ").strip().lower()
        if s == "" and default:
            return default
        if s in choices:
            return s
        print(f"  Please choose one of: {', '.join(choices)}")

def dynamic_pressure(rho: float, v: float) -> float:
    return 0.5 * rho * v * v

def fill_time_wright(n_fill: float, D0: float, v_s: float) -> float:
    # Wright-Field (unreefed): t_f = n * D0 / v_s^0.85
    return n_fill * D0 / (v_s ** 0.85)

def ballistic_parameter(m: float, CDS_p: float, rho: float, v_s: float, t_f: float) -> float:
    # A = 2*m / ((C_D S)_p * rho * v_s * t_f)
    return (2.0 * m) / (CDS_p * rho * v_s * t_f)

def approx_X1(A: float, j: int) -> float:
    # Smooth approximation of Pflanz's X1(A)
    k_by_j = {1: 0.22, 2: 0.30, 3: 0.35, 6: 0.40}
    p_by_j = {1: 0.55, 2: 0.60, 3: 0.65, 6: 0.70}
    k = k_by_j.get(j, 0.30)
    p = p_by_j.get(j, 0.60)
    return max(0.5, 1.0 - k / (1.0 + (A ** p)))

def doherr_corrections(A: float, j: int, phi_deg: float, vs_over_ve: float) -> float:
    # CK = X1 + C1 + C2
    B = A * (vs_over_ve ** 2)
    rootj = math.sqrt(max(j, 0.0))
    C1 = rootj * math.exp(-B)
    s = math.sin(math.radians(-phi_deg))  # vertical down -90 => sin(90)=1
    C2 = rootj * (1.0 - math.exp(-B)) * s * math.exp(-6.0 * A) * (A - 0.25)
    return C1 + C2

def fmt(v, ndp=3):
    return f"{v:.{ndp}f}"

def print_boxed(title, rows, colw=18):
    width = colw * 2 + 7
    print("╔" + "═" * (width - 2) + "╗")
    print("║ " + title.center(width - 4) + " ║")
    print("╠" + "═" * (width - 2) + "╣")
    for label, value, units in rows:
        l = f"{label}:".ljust(colw)
        v = f"{value}".rjust(colw)
        u = f" {units}" if units else ""
        print(f"║ {l} {v}{u} ║")
    print("╚" + "═" * (width - 2) + "╝")

def ensure_csv_header(path, headers):
    new_file = not os.path.exists(path)
    if new_file:
        with open(path, "w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(headers)

def append_csv_row(path, row):
    with open(path, "a", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(row)

def open_with_default_app(path):
    """Open a file in the OS default app (Excel/Numbers/etc.)."""
    try:
        if sys.platform.startswith("win"):
            os.startfile(path)  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.run(["open", path], check=False)
        else:
            subprocess.run(["xdg-open", path], check=False)
        return True
    except Exception as e:
        print(f"(Could not auto-open file: {e})")
        return False

def save_as_dialog_safepath(suggest_name="report.csv"):
    """Simple Save As dialog using Tk (standard lib). Returns chosen path or None."""
    try:
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk()
        root.withdraw()
        root.update()
        path = filedialog.asksaveasfilename(
            title="Save CSV As…",
            defaultextension=".csv",
            initialfile=suggest_name,
            filetypes=[("CSV files", "*.csv"), ("All files", "*.*")]
        )
        root.destroy()
        return path if path else None
    except Exception as e:
        print(f"(Save As dialog unavailable: {e})")
        return None

# ---------- Canopy type database (geometry + opening model) ----------  # NEW
CANOPY_TYPES = {  # nominal → canopy diameter factor + Pflanz j + defaults
    "flat": {
        "desc": "Flat circular",
        "geom_factor": 1.00,   # D_canopy ≈ D_nominal
        "j": 2,
        "cx_hint": "1.3–1.4",
        "cd_default": 1.50,
        "n_fill_default": 4.0,
    },
    "flatcirc": {
        "desc": "Flat circular (high S)",
        "geom_factor": 1.00,
        "j": 6,                # in original script
        "cx_hint": "1.6–1.8",
        "cd_default": 1.50,
        "n_fill_default": 4.0,
    },
    "hemi": {
        "desc": "Hemispherical",
        "geom_factor": 0.90,   # canopy smaller than nominal flat pattern
        "j": 2,
        "cx_hint": "1.4–1.5",
        "cd_default": 1.65,
        "n_fill_default": 3.5,
    },
    "iris": {
        "desc": "Iris/toroidal",
        "geom_factor": 0.78,   # 0.70–0.85 typical → pick ~0.78
        "j": 3,
        "cx_hint": "1.2–1.3",
        "cd_default": 1.75,
        "n_fill_default": 3.0,
    },
    "ribbon": {
        "desc": "Ribbon/slot",
        "geom_factor": 0.80,
        "j": 1,
        "cx_hint": "1.1–1.2",
        "cd_default": 1.50,
        "n_fill_default": 3.5,
    },
    "annular": {
        "desc": "Annular/ring",
        "geom_factor": 0.70,
        "j": 1,
        "cx_hint": "1.1–1.2",
        "cd_default": 1.60,
        "n_fill_default": 3.2,
    },
    "custom": {
        "desc": "Custom / manual",
        "geom_factor": 1.00,   # you’ll override anyway
        "j": 2,
        "cx_hint": "your choice",
        "cd_default": None,
        "n_fill_default": None,
    },
}

# ---------- Build formatted report rows -------------
def build_report_rows(title, inputs, derived):
    """
    Returns a list-of-lists rows for a CSV with columns:
    [Section, Property, Symbol, Metric, Units, Imperial, Units]
    """
    m          = inputs["m"]
    alt_ft     = inputs["alt_ft"]
    rho        = inputs["rho"]
    v_s        = inputs["v_s"]
    D0         = inputs["D0"]
    D_outer    = inputs["D_outer"]
    D_hole     = inputs["D_hole"]
    C_D        = inputs["C_D"]
    n_fill     = inputs["n_fill"]
    j          = inputs["j"]
    Cx         = inputs["Cx"]
    X1_used    = inputs["X1_used"]

    S_p        = derived["S_p"]
    CDS_p      = derived["CDS_p"]
    q          = derived["q"]
    t_f        = derived["t_f"]
    A          = derived["A"]
    CK         = derived["CK"]
    F_p        = derived["F_p"]
    F_with_W   = derived["F_with_W"]

    rows = []
    rows.append([title, "", "", "", "", "", ""])
    rows.append(["Input", "", "", "", "", "", ""])

    # Properties at deployment
    rows.append(["Properties at deployment", "Altitude", "n/a",
                 fmt(ft_to_m(alt_ft),3), "m", fmt(alt_ft,1), "ft"])
    rows.append(["Properties at deployment", "Velocity", "v",
                 fmt(v_s,3), "m/s", fmt(mps_to_fts(v_s),3), "ft/s"])
    rows.append(["Properties at deployment", "Air density", "rho",
                 fmt(rho,3), "kg/m^3", fmt(kgm3_to_slugsft3(rho),3), "slugs/ft^3"])
    rows.append(["Properties at deployment", "Rocket mass", "m",
                 fmt(m,3), "kg", fmt(kg_to_lb(m),3), "lb"])

    # Parachute properties
    rows.append(["Parachute properties", "Canopy Diameter", "n/a",
                 fmt(D_outer,3), "m", fmt(m_to_ft(D_outer),3), "ft"])
    rows.append(["Parachute properties", "Nominal diameter", "D_0",
                 fmt(D0,3), "m", fmt(m_to_ft(D0),3), "ft"])
    rows.append(["Parachute properties", "Drag coefficient", "C_D",
                 fmt(C_D,3), "n/a", fmt(C_D,3), "n/a"])

    # Method constants
    rows.append(["Method constants", "Canopy fill constant", "n",
                 fmt(n_fill,3), "n/a", fmt(n_fill,3), "n/a"])
    rows.append(["Method constants", "Opening-force coefficient", "C_x",
                 fmt(Cx,3), "n/a", fmt(Cx,3), "n/a"])
    rows.append(["Method constants", "Force-reduction factor", "X_1",
                 fmt(X1_used,3), "n/a", fmt(X1_used,3), "n/a"])

    # Output
    rows.append(["Output", "Dynamic pressure", "q",
                 fmt(q,3), "Pa", fmt(pa_to_psf(q),3), "lb/ft^2"])
    rows.append(["Output", "Projected area", "S_p",
                 fmt(S_p,6), "m^2", fmt(m2_to_ft2(S_p),3), "ft^2"])
    rows.append(["Output", "Drag area", "(C_D S)_p",
                 fmt(CDS_p,6), "m^2", fmt(m2_to_ft2(CDS_p),3), "ft^2"])
    rows.append(["Output", "Filling time", "t_f",
                 fmt(t_f,3), "s", fmt(t_f,3), "s"])
    rows.append(["Output", "Ballistic parameter", "A",
                 fmt(A,3), "n/a", fmt(A,3), "n/a"])
    rows.append(["Output", "Opening shock force", "F_x",
                 fmt(F_p,2), "N", fmt(n_to_lbf(F_p),3), "lbf"])
    rows.append(["Output", "With weight of the rocket", "F_x+W",
                 fmt(F_with_W,2), "N", fmt(n_to_lbf(F_with_W),3), "lbf"])
    return rows

# ---------- Interactive ----------
def explain_params():
    print("\nParameters (SI units unless noted):")
    print("  Report title : e.g., 'Main chute, standard Rocketman chute, 0 second delay'")
    print("  m (kg)       : System mass at deployment — rocket + attached bits.")
    print("  alt_ft (ft)  : Deployment altitude above MSL, feet (used to compute air density via built-in ISA).")
    print("  v_s (m/s)    : Speed at line-stretch (when lines go taut).")
    print("  D0 (m)       : Nominal canopy diameter (advertised size).")
    print("  Canopy type  : Chooses geometry factor (canopy/nominal), Pflanz j, and defaults for C_D and n_fill.")
    print("                 Types: flat, flatcirc, hemi, iris, ribbon, annular, custom.")
    print("  Geometry     : Script estimates canopy diameter from D0 & type; you can override and set spill-hole diameter.")
    print("  C_D          : Drag coefficient of fully-open canopy (default based on type, but you can override).")
    print("  n_fill       : Fill constant n (default based on type; unreefed low-porosity ~2.5, standard ~4.0).")
    print("  Cx           : Opening over-inflation coefficient (dimensionless; hint depends on type).")
    print("  X1 override  : Pflanz force-reduction factor (dimensionless). Leave blank to auto-approximate.")
    print("  Doherr opts  : (Optional) flight-path angle phi (deg, vertical down ~ -90) and speed ratio vs/ve.\n")

def run_once():
    explain_params()

    title = input("Report title (for the formatted CSV): ").strip() or "Shock Force Report"

    # Inputs
    m       = ask_float("m (kg): ")
    alt_ft  = ask_float("Deployment altitude alt_ft (feet): ")
    v_s     = ask_float("v_s (m/s): ")

    rho = density_from_alt_ft(alt_ft)
    print(f"  -> ISA density at {alt_ft:.1f} ft: rho = {rho:.5f} kg/m^3")

    # Nominal diameter
    D0  = ask_float("D0 nominal diameter (m): ")

    # Canopy type selection (geometry + opening model) 
    canopy_choices = list(CANOPY_TYPES.keys())
    ctype = ask_choice("Canopy type", canopy_choices, default="flat")
    cinfo = CANOPY_TYPES[ctype]
    geom_factor = cinfo["geom_factor"]
    j = cinfo["j"]
    cx_hint = cinfo["cx_hint"]

    # Estimate canopy diameter from nominal and type    
    est_D_outer = D0 * geom_factor
    print(f"  -> {cinfo['desc']} selected.")
    print(f"  -> Estimated canopy diameter from nominal & type: {est_D_outer:.3f} m ({m_to_ft(est_D_outer):.3f} ft)")
    D_outer = ask_float(
        "Override canopy diameter D_outer (m) [Enter = accept estimate]: ",
        default=est_D_outer,
        allow_blank=False
    )

    # Spill / split hole (if any)
    has_hole = ask_choice("Does the canopy have a spill/split hole?", ["y","n"], default="n")
    D_hole = 0.0
    if has_hole == "y":
        D_hole = ask_float("  Spill/split-hole diameter D_hole (m): ")
    if D_hole > D_outer:
        print("  (Note: hole diameter > outer diameter; clamping hole to outer.)")
        D_hole = D_outer

    # Projected area using CANOPY diameter, not nominal      # IMPORTANT
    S_p = (math.pi / 4.0) * max(0.0, D_outer**2 - D_hole**2)

    # Drag coefficient and fill constant with type defaults  # NEW
    C_D_default = cinfo["cd_default"]
    n_fill_default = cinfo["n_fill_default"]

    if C_D_default is not None:
        C_D = ask_float(f"C_D (full-open drag coefficient) (default {C_D_default}): ",
                        default=C_D_default)
    else:
        C_D = ask_float("C_D (full-open drag coefficient): ")

    if n_fill_default is not None:
        n_fill = ask_float(f"n_fill (fill constant) (default {n_fill_default}): ",
                           default=n_fill_default)
    else:
        n_fill = ask_float("n_fill (2.5 low-porosity; 4.0 standard): ")

    print(f"  -> Drag-area exponent j = {j}  (suggested Cx ~ {cx_hint})")
    Cx = ask_float("Cx (opening over-inflation factor): ")

    X1_override = ask_float("X1 override (blank to auto-approx): ", allow_blank=True)

    use_doherr = ask_choice("Include Doherr corrections (angle & vs/ve)?", ["y","n"], default="n")
    phi_deg = vs_over_ve = None
    if use_doherr == "y":
        phi_deg = ask_float("  Descent flight-path angle phi (deg, vertical down ≈ -90): ")
        vs_over_ve = ask_float("  Speed ratio vs/ve (dimensionless): ")

    # Mega arkward Computation
    CDS_p = C_D * S_p
    q     = dynamic_pressure(rho, v_s)
    t_f   = fill_time_wright(n_fill, D0, v_s)  # uses nominal D0 per Wright-Field
    A     = ballistic_parameter(m, CDS_p, rho, v_s, t_f)
    X1    = X1_override if X1_override is not None else approx_X1(A, int(round(j)))
    CK    = X1 + (doherr_corrections(A, int(round(j)), phi_deg, vs_over_ve) if use_doherr == "y" else 0.0)
    F_p   = CDS_p * q * Cx * CK
    W     = m * 9.80665
    F_with_W = F_p + W

    # Pretty console shit
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    header_rows = [("Title", title, ""), ("Timestamp", now, ""), ("Canopy type", ctype, "")]
    input_rows  = [
        ("m", fmt(m,3), "kg"), ("altitude", fmt(alt_ft,1), "ft"),
        ("rho (ISA)", fmt(rho,5), "kg/m^3"), ("v_s", fmt(v_s,3), "m/s"),
        ("D0 (nominal)", fmt(D0,4), "m"),
        ("D_outer", fmt(D_outer,4), "m"), ("D_hole", fmt(D_hole,4), "m"),
        ("S_p (proj.)", fmt(S_p,6), "m^2"),
        ("C_D", fmt(C_D,3), "-"), ("n_fill", fmt(n_fill,3), "-"),
        ("j", fmt(j,0), "-"), ("Cx", fmt(Cx,3), "-"),
        ("X1 used", fmt(X1,3), "")
    ]
    result_rows = [
        ("(C_D S)_p", fmt(CDS_p,6), "m^2"),
        ("q", fmt(q,3), "Pa"),
        ("t_f", fmt(t_f,5), "s"),
        ("A (ballistic)", fmt(A,3), "-"),
        ("CK total", fmt(CK,3), "-"),
        ("F_p (peak)", fmt(F_p,2), "N"),
        ("F_p + Weight", fmt(F_with_W,2), "N"),
    ]
    print(""); print_boxed("Shock Force Calculator — Summary", header_rows, colw=18)
    print_boxed("Inputs", input_rows, colw=18)
    print_boxed("Derived Results", result_rows, colw=18)

    # Session CSV (append a row)
    headers = [
        "timestamp","title","canopy_type","m_kg","alt_ft","rho_kgpm3","v_s_mps",
        "D0_m","D_outer_m","D_hole_m","S_p_m2","C_D","n_fill","j","Cx",
        "X1_used","CK_total","CDS_p_m2","q_Pa","t_f_s","A","F_p_N","F_plus_W_N"
    ]
    ensure_csv_header(CSV_PATH, headers)
    csv_row = [now, title, ctype, m, alt_ft, rho, v_s, D0, D_outer, D_hole, S_p, C_D, n_fill, j, Cx,
               X1, CK, CDS_p, q, t_f, A, F_p, F_with_W]
    append_csv_row(CSV_PATH, csv_row)
    print(f"\nSaved session log ➜ {CSV_PATH}")

    # FORMATTED 
    report_headers = ["Section", "Property", "Symbol", "Metric", "Units", "Imperial", "Units"]
    formatted_rows = build_report_rows(
        title,
        inputs={
            "m": m, "alt_ft": alt_ft, "rho": rho, "v_s": v_s,
            "D0": D0, "D_outer": D_outer, "D_hole": D_hole,
            "C_D": C_D, "n_fill": n_fill, "j": j, "Cx": Cx,
            "X1_used": X1
        },
        derived={
            "S_p": S_p, "CDS_p": CDS_p, "q": q, "t_f": t_f, "A": A,
            "CK": CK, "F_p": F_p, "F_with_W": F_with_W
        }
    )
    tmp = tempfile.NamedTemporaryFile(prefix="shock_report_", suffix=".csv", delete=False)
    tmp_path = tmp.name
    tmp.close()
    with open(tmp_path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(report_headers)
        w.writerows(formatted_rows)

    print(f"Opening report CSV ➜ {tmp_path}")
    opened = open_with_default_app(tmp_path)
    if not opened:
        print("If it didn't open, open this path manually (copy/paste above).")

    # Optional Save As
    choice_saveas = ask_choice("Do you want a 'Save As…' dialog for the report now?", ["y","n"], default="n")
    if choice_saveas == "y":
        dest = save_as_dialog_safepath(suggest_name=f"shock_report_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv")
        if dest:
            try:
                with open(dest, "w", newline="") as f:
                    w = csv.writer(f)
                    w.writerow(report_headers)
                    w.writerows(formatted_rows)
                print(f"Saved copy ➜ {dest}")
            except Exception as e:
                print(f"Couldn't save to chosen location: {e}")

    print("")  # spacing
    return F_p

if __name__ == "__main__":
    while True:
        try:
            run_once()
        except KeyboardInterrupt:
            print("\nAborted.")
            break
        again = ask_choice("Run another case?", ["y","n"], default="n")
        if again == "n":
            break
