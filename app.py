import math
from pathlib import Path

import pandas as pd
import streamlit as st

DB_PATH = Path("Improved_Firefighter_Functional_Fitness_Database_v2.xlsx")

WEEK_INTENSITY = {
    1: ("Base", 0.70),
    2: ("Accumulation", 0.75),
    3: ("Peak", 0.825),
    4: ("Deload", 0.60),
}

BASE_LIFTS = {
    "BL001": "Back Squat",
    "BL002": "Bench Press",
    "BL003": "Deadlift",
    "BL004": "Overhead Press",
    "BL005": "Weighted Pull-up",
}


@st.cache_data
def load_database(path: Path):
    exercises = pd.read_excel(path, sheet_name="Exercises")
    base_lifts = pd.read_excel(path, sheet_name="BaseLifts")
    return exercises, base_lifts


def clean_df(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["Difficulty"] = pd.to_numeric(df["Difficulty"], errors="coerce")
    df["RelativeLoadFactor"] = pd.to_numeric(df["RelativeLoadFactor"], errors="coerce")
    df["RangeMin"] = pd.to_numeric(df["RangeMin"], errors="coerce")
    df["RangeMax"] = pd.to_numeric(df["RangeMax"], errors="coerce")
    return df


def weighted_sample(df: pd.DataFrame, n: int = 1) -> pd.DataFrame:
    if df.empty:
        return pd.DataFrame()

    weights = None
    if "SelectionWeight" in df.columns:
        weights = pd.to_numeric(df["SelectionWeight"], errors="coerce").fillna(1).clip(lower=0.1)

    return df.sample(n=min(n, len(df)), weights=weights)


def pick_one(df: pd.DataFrame, **filters) -> pd.DataFrame:
    pool = df.copy()

    for col, val in filters.items():
        if val is None:
            continue
        if isinstance(val, list):
            pool = pool[pool[col].isin(val)]
        else:
            pool = pool[pool[col] == val]

    return weighted_sample(pool, 1)


def round_to_5(x: float) -> int:
    return int(round(x / 5) * 5)


def suggested_load(row, one_rms, intensity):
    base_id = row.get("BaseLiftID")
    rlf = row.get("RelativeLoadFactor")

    if pd.isna(base_id) or pd.isna(rlf):
        return ""

    base_1rm = one_rms.get(str(base_id), 0)
    if not base_1rm:
        return ""

    exercise_1rm = base_1rm * float(rlf)
    working_weight = exercise_1rm * intensity
    return f"{round_to_5(working_weight)} lb"


def prescribe_sets_reps(row, day, high_fatigue=False):
    if day == 4:
        sets, reps = 3, "2-4"
    elif day == 2:
        sets, reps = 2, "30-60 sec / controlled reps"
    elif day == 1:
        sets, reps = 3, "task quality"
    elif day == 3:
        sets, reps = 3, "8-12"
    elif day == 5:
        sets, reps = 4, "3-5"
    else:
        sets, reps = 3, "6-10"

    if high_fatigue:
        sets = max(1, math.ceil(sets * 0.60))

    return sets, reps


def format_workout(rows, day, one_rms, intensity, high_fatigue=False):
    output = []

    for _, row in rows.iterrows():
        sets, reps = prescribe_sets_reps(row, day, high_fatigue)

        output.append({
            "Exercise": row.get("ExerciseName", ""),
            "Pattern": row.get("PrimaryPattern", ""),
            "Tactical Pattern": row.get("TacticalOccupationalPattern", ""),
            "Sets": sets,
            "Reps / Time": reps,
            "Suggested Load": suggested_load(row, one_rms, intensity),
            "Difficulty": row.get("Difficulty", ""),
            "Notes": row.get("Notes", ""),
        })

    return pd.DataFrame(output)


def generate_day(df, day):
    picks = []

    if day == 1:
        # Tactical day: select specific occupational patterns.
        picks.append(pick_one(df, TacticalOccupationalPattern="Crawl"))
        picks.append(pick_one(df, TacticalOccupationalPattern="Ground Transition"))
        picks.append(pick_one(df, TacticalOccupationalPattern="Fireground Task Simulation"))

    elif day == 2:
        # Recovery day: mobility + core emphasis.
        pool = df[(df["Modality"] == "Mobility") & (df["PrimaryPattern"] == "Core")]
        picks.append(weighted_sample(pool, 4))

    elif day == 3:
        # Hypertrophy day: unilateral strength balance + Zone 2 carry.
        unilateral = df[df["Laterality"] == "Unilateral/Alternating"]
        picks.append(pick_one(unilateral, PrimaryPattern="Lunge"))
        picks.append(pick_one(unilateral, PrimaryPattern="Horizontal Push"))
        picks.append(pick_one(unilateral, PrimaryPattern="Horizontal Pull"))

        carry_pool = df[df["PrimaryPattern"] == "Loaded Carry/Locomotion"]
        picks.append(weighted_sample(carry_pool, 1))

    elif day == 4:
        # Power primer: low difficulty, low volume, fast intent.
        pool = df[
            (df["Difficulty"].isin([1, 2]))
            & (~df["MovementSubtype"].fillna("").str.contains("Eccentric", case=False))
        ]
        picks.append(weighted_sample(pool, 3))

    elif day == 5:
        # Max strength: base-lift pattern matching.
        strength_pool = df[
            (df["BaseLiftID"].notna())
            | (df["RelativeLoadFactor"].notna())
            | (df["LiftType"].isin(["Primary", "Secondary"]))
        ]
        picks.append(pick_one(strength_pool, PrimaryPattern="Squat"))
        picks.append(pick_one(strength_pool, PrimaryPattern="Hinge"))
        picks.append(pick_one(strength_pool, PrimaryPattern="Vertical Push"))
        picks.append(pick_one(strength_pool, PrimaryPattern="Vertical Pull"))

    elif day == 6:
        # Optional capacity / mixed modal day.
        pool = df[df["Modality"].isin(["Work Capacity", "Cardio", "Grip"])]
        picks.append(weighted_sample(pool, 4))

    picks = [p for p in picks if not p.empty]

    if not picks:
        return pd.DataFrame()

    return pd.concat(picks, ignore_index=True).drop_duplicates("ExerciseID")


def apply_fatigue_rules(workout, df, day, sleep_location, sleep_hours, calls):
    high_fatigue = False
    protocol_note = "Normal readiness."

    if day == 1:
        return workout, high_fatigue, "Day 1 tactical session: shift-fatigue rules intentionally not applied."

    if day in [2, 3] and (sleep_hours < 4 or calls > 3):
        high_fatigue = True
        protocol_note = "HIGH FATIGUE PROTOCOL active: volume reduced by 40%."

        if day == 3:
            carry = workout[workout["PrimaryPattern"] == "Loaded Carry/Locomotion"]
            mobility = df[df["Modality"] == "Mobility"]
            mobility_pick = weighted_sample(mobility, 2)
            workout = pd.concat([carry, mobility_pick], ignore_index=True).drop_duplicates("ExerciseID")
            protocol_note = (
                "HIGH FATIGUE PROTOCOL active: hypertrophy work removed. "
                "Only Zone 2 carry plus mobility is prescribed."
            )

    return workout, high_fatigue, protocol_note


def advance_day():
    st.session_state.current_day += 1

    if st.session_state.current_day > 6:
        st.session_state.current_day = 1
        st.session_state.current_week += 1

    if st.session_state.current_week > 4:
        st.session_state.current_week = 1


def reset_cycle():
    st.session_state.current_day = 1
    st.session_state.current_week = 1


st.set_page_config(
    page_title="Firefighter Functional Fitness Programmer",
    page_icon="🔥",
    layout="wide",
)

st.title("🔥 Firefighter Functional Fitness Programmer")

if not DB_PATH.exists():
    st.error(f"Database not found: {DB_PATH}")
    st.stop()

df, base_lifts_df = load_database(DB_PATH)
df = clean_df(df)

if "current_day" not in st.session_state:
    st.session_state.current_day = 1

if "current_week" not in st.session_state:
    st.session_state.current_week = 1

for lift_id, lift_name in BASE_LIFTS.items():
    key = f"one_rm_{lift_id}"
    if key not in st.session_state:
        st.session_state[key] = 0

with st.sidebar:
    st.header("User Profile")

    st.subheader("Base Lift 1RMs")
    for lift_id, lift_name in BASE_LIFTS.items():
        st.session_state[f"one_rm_{lift_id}"] = st.number_input(
            f"{lift_id}: {lift_name}",
            min_value=0,
            max_value=1000,
            step=5,
            value=int(st.session_state[f"one_rm_{lift_id}"]),
        )

    st.divider()

    st.subheader("Cycle Controls")
    st.metric("Current Week", st.session_state.current_week)
    st.metric("Current Day", st.session_state.current_day)

    col_a, col_b = st.columns(2)
    with col_a:
        st.button("Advance Day", on_click=advance_day)
    with col_b:
        st.button("Reset Cycle", on_click=reset_cycle)

week_name, intensity = WEEK_INTENSITY[st.session_state.current_week]
day = st.session_state.current_day

st.subheader(f"Week {st.session_state.current_week}: {week_name}")
st.caption(f"Intensity multiplier: {intensity * 100:.1f}%")

col1, col2, col3 = st.columns(3)
with col1:
    sleep_location = st.radio(
        "Did you sleep at home or at the firehouse last night?",
        ["Home", "Firehouse"],
        horizontal=True,
    )

with col2:
    sleep_hours = st.number_input(
        "How many hours of sleep did you get?",
        min_value=0.0,
        max_value=12.0,
        step=0.5,
        value=7.0,
    )

with col3:
    if sleep_location == "Firehouse":
        calls = st.number_input(
            "How many calls did you run overnight?",
            min_value=0,
            max_value=30,
            step=1,
            value=0,
        )
    else:
        calls = 0
        st.metric("Overnight Calls", "N/A")

one_rms = {
    lift_id: st.session_state[f"one_rm_{lift_id}"]
    for lift_id in BASE_LIFTS
}

st.divider()

day_names = {
    1: "Tactical",
    2: "Recovery",
    3: "Hypertrophy",
    4: "Power Primer",
    5: "Max Strength",
    6: "Capacity / Optional",
}

st.header(f"Day {day}: {day_names.get(day, 'Training')}")

if st.button("Generate Today's Workout", type="primary"):
    raw_workout = generate_day(df, day)

    workout, high_fatigue, protocol_note = apply_fatigue_rules(
        raw_workout,
        df,
        day,
        sleep_location,
        sleep_hours,
        calls,
    )

    if workout.empty:
        st.warning("No valid exercises found for this day using the current database filters.")
        st.stop()

    final = format_workout(
        workout,
        day=day,
        one_rms=one_rms,
        intensity=intensity,
        high_fatigue=high_fatigue,
    )

    readiness_status = "High Fatigue" if high_fatigue else "Ready"
    st.metric("Readiness Status", readiness_status)
    st.info(protocol_note)

    st.markdown("### Today's Autoregulated Workout")
    st.dataframe(final, use_container_width=True, hide_index=True)

    load_rows = final[final["Suggested Load"] != ""]
    if not load_rows.empty:
        st.markdown("### Suggested Working Loads")
        load_cols = st.columns(min(4, len(load_rows)))

        for i, (_, row) in enumerate(load_rows.iterrows()):
            with load_cols[i % len(load_cols)]:
                st.metric(row["Exercise"], row["Suggested Load"])

    st.markdown("### Coaching Notes")
    if high_fatigue:
        st.warning(
            "Keep nasal breathing, crisp movement quality, and leave 3-4 reps in reserve. "
            "Do not chase intensity today."
        )
    elif day == 4:
        st.success(
            "Move fast, stop every set before speed drops, and keep reps strictly between 2-4."
        )
    elif day == 5:
        st.success(
            "Prioritize bracing, full setup discipline, and strong reps. No grinders."
        )
    else:
        st.success(
            "Train with intent, but keep technique and occupational transfer as the priority."
        )
else:
    st.caption("Complete the readiness intake, then generate the randomized workout.")