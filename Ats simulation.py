"""
=============================================================
  PLC-Based Automatic Transfer System (ATS) Simulation
  Using Household Electric Power Consumption Dataset
  
  Project: DG Automation using PLC and SCADA Systems
  Internship Demonstration Script
=============================================================
"""

import pandas as pd
import numpy as np
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
from datetime import datetime
import time

# ─────────────────────────────────────────
#  CONFIGURATION / PLC PARAMETERS
# ─────────────────────────────────────────
VOLTAGE_THRESHOLD       = 200.0   # Volts — below this = mains failure
FAILURE_CONFIRM_STEPS   = 3       # Consecutive low-voltage readings before triggering
DG_STABILIZE_STEPS      = 5       # Time steps for DG to stabilize (simulates 30-45 sec)
COOLDOWN_STEPS          = 4       # Time steps for DG cooldown before stopping
MAINS_RESTORE_STEPS     = 3       # Consecutive healthy readings before transferring back
MAX_ROWS                = 300     # Rows to simulate (keep demo short)

# ─────────────────────────────────────────
#  ATS SYSTEM STATES  (like PLC rungs)
# ─────────────────────────────────────────
IDLE            = "IDLE"
DG_STARTING     = "DG_STARTING"
DG_RUNNING      = "DG_RUNNING"       # DG stable but load not yet transferred
ON_DG           = "ON_DG"
RETURN_TO_MAINS = "RETURN_TO_MAINS"
COOLDOWN        = "COOLDOWN"

# ─────────────────────────────────────────
#  HELPER: PRETTY LOG PRINTER
# ─────────────────────────────────────────
def log(step, timestamp, state, message, voltage=None):
    v_str = f"  [V={voltage:.1f}V]" if voltage is not None else ""
    print(f"[Step {step:>4}] {str(timestamp)[:16]}  |  {state:<16}  |  {message}{v_str}")


# ─────────────────────────────────────────────────────────────────────────────
#  STEP 1 — LOAD DATASET
#  The Kaggle dataset uses semicolons as separators and '?' for missing values.
#  We generate a synthetic fallback if the file is not present.
# ─────────────────────────────────────────────────────────────────────────────
def load_dataset(filepath="household_power_consumption.txt"):
    try:
        df = pd.read_csv(
            filepath,
            sep=";",
            na_values=["?"],
            parse_dates={"Datetime": ["Date", "Time"]},
            dayfirst=True,
            low_memory=False
        )
        df = df[["Datetime", "Voltage"]].dropna().reset_index(drop=True)
        print(f"✔  Dataset loaded: {len(df):,} rows  |  Columns: {list(df.columns)}")
    except FileNotFoundError:
        print("⚠  Dataset file not found — generating SYNTHETIC voltage data for demo.\n")
        df = generate_synthetic_data()
    return df


def generate_synthetic_data(n=MAX_ROWS + 50):
    """
    Synthetic voltage series that intentionally drops twice to trigger ATS.
    Mimics real-world mains fluctuation patterns.
    """
    np.random.seed(42)
    timestamps = pd.date_range("2024-01-01 08:00", periods=n, freq="1min")
    voltage    = np.random.normal(loc=230, scale=3, size=n)

    # Inject Fault 1: rows 50–70
    voltage[50:70] = np.random.uniform(170, 195, size=20)

    # Inject Fault 2: rows 180–210
    voltage[180:210] = np.random.uniform(160, 190, size=30)

    df = pd.DataFrame({"Datetime": timestamps, "Voltage": voltage})
    print(f"✔  Synthetic dataset generated: {len(df)} rows")
    return df


# ─────────────────────────────────────────────────────────────────────────────
#  STEP 2 — ATS STATE MACHINE SIMULATION
#  Mimics a PLC ladder logic scan cycle, one row = one scan.
# ─────────────────────────────────────────────────────────────────────────────
def run_ats_simulation(df):
    """
    Simulates the ATS controller scanning voltage row-by-row.
    Returns a list of state records for plotting.
    """

    # --- Internal PLC registers / counters ---
    state             = IDLE
    failure_counter   = 0   # counts consecutive low-voltage readings
    restore_counter   = 0   # counts consecutive healthy readings after fault
    dg_timer          = 0   # counts steps since DG started
    cooldown_timer    = 0   # counts cooldown steps
    mains_breaker     = "CLOSED"   # physical breaker status
    dg_breaker        = "OPEN"

    records = []   # for plotting later

    print("\n" + "=" * 75)
    print("  ATS SIMULATION START — PLC SCAN CYCLE BEGINS")
    print("=" * 75)
    print(f"  {'Step':>4}  {'Timestamp':<17}  {'State':<16}  {'Event / Log':<35}  {'Voltage'}")
    print("-" * 75)

    for step, row in df.head(MAX_ROWS).iterrows():
        voltage   = row["Voltage"]
        timestamp = row["Datetime"]
        mains_ok  = voltage >= VOLTAGE_THRESHOLD  # Boolean: is mains healthy?

        # ── STATE: IDLE ────────────────────────────────────────────
        if state == IDLE:
            if not mains_ok:
                failure_counter += 1
                if failure_counter >= FAILURE_CONFIRM_STEPS:
                    # Confirmed failure after N consecutive bad readings
                    log(step, timestamp, state, "⚡ Mains Failure Detected!", voltage)
                    log(step, timestamp, state, "🔁 DG Starting...", voltage)
                    state           = DG_STARTING
                    dg_timer        = 0
                    failure_counter = 0
                else:
                    log(step, timestamp, state,
                        f"Low voltage reading ({failure_counter}/{FAILURE_CONFIRM_STEPS})", voltage)
            else:
                failure_counter = 0   # reset if mains recovered quickly
                log(step, timestamp, state, "Mains Healthy ✓", voltage)

        # ── STATE: DG_STARTING ─────────────────────────────────────
        elif state == DG_STARTING:
            dg_timer += 1
            log(step, timestamp, state,
                f"DG Cranking... ({dg_timer}/{DG_STABILIZE_STEPS} steps)", voltage)
            if dg_timer >= DG_STABILIZE_STEPS:
                log(step, timestamp, state, "✅ DG Stabilized — Ready to Load", voltage)
                state = DG_RUNNING

        # ── STATE: DG_RUNNING (transfer sequence) ──────────────────
        elif state == DG_RUNNING:
            log(step, timestamp, state, "🔀 Transferring Load to DG...", voltage)
            log(step, timestamp, state, "   → Mains Breaker: OPEN", voltage)
            log(step, timestamp, state, "   → DG Breaker:    CLOSE", voltage)
            mains_breaker = "OPEN"
            dg_breaker    = "CLOSED"
            log(step, timestamp, state, "⚡ Load Transferred to DG", voltage)
            state           = ON_DG
            restore_counter = 0

        # ── STATE: ON_DG — monitoring mains return ─────────────────
        elif state == ON_DG:
            if mains_ok:
                restore_counter += 1
                log(step, timestamp, state,
                    f"Mains signal returning... ({restore_counter}/{MAINS_RESTORE_STEPS})", voltage)
                if restore_counter >= MAINS_RESTORE_STEPS:
                    log(step, timestamp, state, "🟢 Mains Restored — Starting Transfer Back", voltage)
                    state = RETURN_TO_MAINS
            else:
                restore_counter = 0
                log(step, timestamp, state, "Running on DG — Mains still absent", voltage)

        # ── STATE: RETURN_TO_MAINS ─────────────────────────────────
        elif state == RETURN_TO_MAINS:
            log(step, timestamp, state, "🔀 Retransferring Load to Mains...", voltage)
            log(step, timestamp, state, "   → DG Breaker:    OPEN", voltage)
            log(step, timestamp, state, "   → Mains Breaker: CLOSE", voltage)
            dg_breaker    = "OPEN"
            mains_breaker = "CLOSED"
            log(step, timestamp, state, "✅ Load Back on Mains", voltage)
            state          = COOLDOWN
            cooldown_timer = 0

        # ── STATE: COOLDOWN — DG unloaded, cooling down ────────────
        elif state == COOLDOWN:
            cooldown_timer += 1
            log(step, timestamp, state,
                f"DG Cooling Down... ({cooldown_timer}/{COOLDOWN_STEPS} steps)", voltage)
            if cooldown_timer >= COOLDOWN_STEPS:
                log(step, timestamp, state, "🛑 DG Stopped — System Back to IDLE", voltage)
                state = IDLE

        # Save record for plotting
        records.append({
            "step"           : step,
            "timestamp"      : timestamp,
            "voltage"        : voltage,
            "state"          : state,
            "mains_breaker"  : mains_breaker,
            "dg_breaker"     : dg_breaker
        })

    print("=" * 75)
    print("  ATS SIMULATION COMPLETE")
    print("=" * 75)
    return pd.DataFrame(records)


# ─────────────────────────────────────────────────────────────────────────────
#  STEP 3 — PLOT: Voltage vs ATS State
# ─────────────────────────────────────────────────────────────────────────────
STATE_COLORS = {
    IDLE            : "#2ecc71",   # green
    DG_STARTING     : "#f39c12",   # orange
    DG_RUNNING      : "#e67e22",   # dark orange
    ON_DG           : "#e74c3c",   # red
    RETURN_TO_MAINS : "#3498db",   # blue
    COOLDOWN        : "#9b59b6",   # purple
}
STATE_NUM = {
    IDLE: 0, DG_STARTING: 1, DG_RUNNING: 2,
    ON_DG: 3, RETURN_TO_MAINS: 4, COOLDOWN: 5
}

def plot_results(records):
    fig, axes = plt.subplots(3, 1, figsize=(14, 10), sharex=True,
                             gridspec_kw={"height_ratios": [3, 1.5, 1]})
    fig.patch.set_facecolor("#0d1117")
    for ax in axes:
        ax.set_facecolor("#161b22")
        ax.tick_params(colors="#c9d1d9")
        ax.spines[:].set_color("#30363d")
        ax.yaxis.label.set_color("#c9d1d9")
        ax.title.set_color("#e6edf3")

    steps   = records["step"]
    voltage = records["voltage"]
    state   = records["state"]
    colors  = state.map(STATE_COLORS)

    # ── Panel 1: Voltage waveform ──────────────────────────────────
    ax1 = axes[0]
    ax1.plot(steps, voltage, color="#58a6ff", linewidth=1.2, alpha=0.9, label="Mains Voltage")
    ax1.axhline(VOLTAGE_THRESHOLD, color="#ff7b72", linestyle="--",
                linewidth=1.2, label=f"Threshold ({VOLTAGE_THRESHOLD}V)")
    ax1.fill_between(steps, voltage, VOLTAGE_THRESHOLD,
                     where=(voltage < VOLTAGE_THRESHOLD),
                     color="#ff7b72", alpha=0.15, label="Fault Zone")
    ax1.set_ylabel("Voltage (V)")
    ax1.set_title("PLC-Based ATS Simulation — Voltage & State Trace", fontsize=13, pad=10)
    ax1.legend(loc="upper right", facecolor="#21262d", edgecolor="#30363d",
               labelcolor="#c9d1d9", fontsize=9)
    ax1.set_ylim(150, 260)

    # ── Panel 2: ATS State bar (colour-coded) ─────────────────────
    ax2 = axes[1]
    state_num = state.map(STATE_NUM)
    for i in range(len(records) - 1):
        ax2.fill_betweenx(
            [0, 1],
            steps.iloc[i], steps.iloc[i + 1],
            color=STATE_COLORS.get(state.iloc[i], "#444")
        )
    ax2.set_ylabel("ATS State")
    ax2.set_yticks([])
    # legend
    patches = [mpatches.Patch(color=c, label=s) for s, c in STATE_COLORS.items()]
    ax2.legend(handles=patches, loc="upper right", facecolor="#21262d",
               edgecolor="#30363d", labelcolor="#c9d1d9", fontsize=8,
               ncol=3)

    # ── Panel 3: Breaker status ────────────────────────────────────
    ax3 = axes[2]
    mains_open = (records["mains_breaker"] == "OPEN").astype(int)
    dg_closed  = (records["dg_breaker"] == "CLOSED").astype(int)
    ax3.step(steps, mains_open,  color="#ff7b72", linewidth=1.5, label="Mains Breaker OPEN")
    ax3.step(steps, dg_closed,   color="#3fb950", linewidth=1.5, label="DG Breaker CLOSED",
             linestyle="--")
    ax3.set_ylim(-0.1, 1.4)
    ax3.set_yticks([0, 1])
    ax3.set_yticklabels(["OFF", "ON"])
    ax3.set_ylabel("Breaker")
    ax3.set_xlabel("Simulation Step")
    ax3.legend(loc="upper right", facecolor="#21262d", edgecolor="#30363d",
               labelcolor="#c9d1d9", fontsize=9)

    plt.tight_layout(pad=1.5)
    out = "ats_simulation_plot.png"
    plt.savefig(out, dpi=150, bbox_inches="tight", facecolor=fig.get_facecolor())
    print(f"\n📊 Plot saved → {out}")
    plt.show()


# ─────────────────────────────────────────
#  MAIN ENTRY POINT
# ─────────────────────────────────────────
if __name__ == "__main__":
    print("\n" + "=" * 55)
    print("  DG AUTOMATION — ATS PLC SIMULATION")
    print("  Internship Project Demonstration")
    print("=" * 55 + "\n")

    # 1. Load (or synthesize) dataset
    df = load_dataset("household_power_consumption.txt")

    # 2. Run state machine simulation
    records = run_ats_simulation(df)

    # 3. Summary
    print(f"\n📋 State Distribution across {len(records)} simulated steps:")
    print(records["state"].value_counts().to_string())

    # 4. Plot results
    plot_results(records)