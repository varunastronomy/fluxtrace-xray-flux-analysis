#!/usr/bin/python3
# Standalone final flux fitter.
# This file embeds the reusable helpers from flux_fit.py so it can run without
# importing the neighboring flux_fit.py or error_report.py modules.
import csv
from datetime import datetime
import math
import os
from pathlib import Path
import re
import readline
import sys
from collections import Counter, OrderedDict, defaultdict
from unittest.mock import patch

os.environ.setdefault("MPLBACKEND", "Agg")

import xspec

standard_folders = []
standard_subfolders = []
obsid_names = []
xcm_files = []
flux_type_names = ["absorbed_flux", "unabsorbed_flux", "bolometric_flux"]
fit_commands = [
    "save",
    "fit",
    "refit",
    "errors",
    "show",
    "freeze",
    "set",
    "ignore",
    "notice",
    "skip",
    "next",
    "q",
    "quit",
    "exit",
    "help",
]


class TeeStream:
    def __init__(self, *streams):
        self.streams = streams
        self.encoding = getattr(streams[0], "encoding", None)
        self.errors = getattr(streams[0], "errors", None)

    def write(self, text):
        for stream in self.streams:
            stream.write(text)
            stream.flush()

    def flush(self):
        for stream in self.streams:
            stream.flush()

    def fileno(self):
        return self.streams[0].fileno()

    def isatty(self):
        return self.streams[0].isatty()


def configure_completion(completer):
    readline.set_completer(completer)

    try:
        readline.set_completer_delims(" \t\n")
    except Exception:
        pass

    if "libedit" in (readline.__doc__ or "").lower():
        bindings = ["bind ^I rl_complete"]
    else:
        bindings = ["tab: complete", '"\\t": complete']

    for binding in bindings:
        try:
            readline.parse_and_bind(binding)
        except Exception:
            pass


def expand_unique_prefix(value, candidates):
    if not value or value in candidates:
        return value

    matches = [candidate for candidate in candidates if candidate.startswith(value)]

    if len(matches) == 1:
        print(f"Using {matches[0]}")
        return matches[0]

    return value


def prompt_with_completion(prompt, completer, default="", candidates=None):
    configure_completion(completer)
    value = input(prompt).strip() or default

    if candidates is not None:
        value = expand_unique_prefix(value, candidates)

    return value


def get_observations_from_list(list_file):
    if not Path(list_file).is_file():
        print(f"List file not found: {list_file}")
        return []

    observations = []

    for line in Path(list_file).read_text().splitlines():
        name = line.strip()

        if not name or name.startswith("#"):
            continue

        folder = Path(name)

        if folder.is_dir():
            observations.append(folder)
        else:
            print(f"Skipping {name}: observation folder not found")

    return observations


def complete_list_file(text, state):
    matches = [
        path.name
        for path in Path(".").iterdir()
        if path.is_file() and path.name.startswith(text) and path.suffix in [".txt", ".list"]
    ]

    if state < len(matches):
        return matches[state]

    return None


def get_list_file_candidates():
    return sorted(
        path.name
        for path in Path(".").iterdir()
        if path.is_file() and path.suffix in [".txt", ".list"]
    )


def get_standard_folders(observations):
    common_folders = None

    for obs in observations:
        folders = {folder.name for folder in obs.iterdir() if folder.is_dir()}

        if common_folders is None:
            common_folders = folders
        else:
            common_folders = common_folders & folders

    return sorted(common_folders or [])


def get_standard_subfolders(observations, folder_name):
    common_subfolders = None

    for obs in observations:
        work_dir = obs / folder_name
        subfolders = {folder.name for folder in work_dir.iterdir() if folder.is_dir()}

        if common_subfolders is None:
            common_subfolders = subfolders
        else:
            common_subfolders = common_subfolders & subfolders

    return sorted(common_subfolders or [])


def complete_folder(text, state):
    matches = [name for name in standard_folders if name.startswith(text)]

    if state < len(matches):
        return matches[state]

    return None


def complete_subfolder(text, state):
    candidates = ["."] + standard_subfolders
    matches = [name for name in candidates if name.startswith(text)]

    if state < len(matches):
        return matches[state]

    return None


def complete_obsid(text, state):
    before_cursor = readline.get_line_buffer()

    if before_cursor.endswith(" "):
        current = ""
    else:
        current = before_cursor.split()[-1] if before_cursor.split() else text

    candidates = ["all"] + obsid_names
    matches = [name for name in candidates if name.startswith(current)]

    if state < len(matches):
        prefix = before_cursor[: len(before_cursor) - len(current)]
        return prefix + matches[state]

    return None


def complete_xcm_file(text, state):
    matches = [path.name for path in xcm_files if path.name.startswith(text)]

    if state < len(matches):
        return matches[state]

    return None


def complete_flux_type(text, state):
    matches = [name for name in flux_type_names if name.startswith(text)]

    if state < len(matches):
        return matches[state]

    return None


def complete_fit_command(text, state):
    before_cursor = readline.get_line_buffer()

    if before_cursor.strip() and " " in before_cursor.strip():
        return None

    matches = [name for name in fit_commands if name.startswith(text)]

    if state < len(matches):
        return matches[state]

    return None


def get_standard_paths(observations):
    paths = []

    for folder in get_standard_folders(observations):
        paths.append(folder)

        for subfolder in get_standard_subfolders(observations, folder):
            paths.append(f"{folder}/{subfolder}")

    return sorted(paths)


def expand_obsid_selection(selection, available_obsids):
    if selection == "all":
        return available_obsids

    selected = []

    for token in selection.split():
        if "-" in token:
            start, stop = token.split("-", 1)

            if start not in available_obsids or stop not in available_obsids:
                print(f"Selected ObsID range not found: {token}")
                raise SystemExit

            start_index = available_obsids.index(start)
            stop_index = available_obsids.index(stop)

            if start_index <= stop_index:
                range_obsids = available_obsids[start_index:stop_index + 1]
            else:
                range_obsids = available_obsids[stop_index:start_index + 1]

            for obsid in range_obsids:
                if obsid not in selected:
                    selected.append(obsid)
        else:
            if token not in available_obsids:
                print(f"Selected ObsID not found: {token}")
                raise SystemExit

            if token not in selected:
                selected.append(token)

    return selected


def parse_energy_range(text):
    cleaned = text.strip().replace(":", "-")
    parts = [part.strip() for part in cleaned.split("-", 1)]

    if len(parts) != 2:
        raise ValueError("Energy range must look like 0.6-8.0")

    low = float(parts[0])
    high = float(parts[1])

    if low <= 0 or high <= low:
        raise ValueError("Energy range must have positive low < high")

    return low, high


def format_energy_range(energy_range):
    if energy_range is None:
        return "saved in model"

    return f"{energy_range[0]:g}-{energy_range[1]:g}"


def safe_name(text):
    text = re.sub(r"\s+", "", text)
    text = re.sub(r"[^A-Za-z0-9_.+-]+", "-", text)
    return text.strip("-") or "model"


def find_source_spectrum(spectra_dir):
    source_files = sorted(spectra_dir.glob("*_sr.pha"))

    if len(source_files) == 1:
        return source_files[0]

    if not source_files:
        print(f"No *_sr.pha file found in {spectra_dir}")
    else:
        print(f"Multiple *_sr.pha files found in {spectra_dir}:")
        for path in source_files:
            print(f"  {path.name}")

    return None


def select_model_file(search_dir):
    global xcm_files

    search_dir = Path(search_dir)
    xcm_files = sorted(search_dir.glob("*.xcm"))

    if not xcm_files:
        print(f"No .xcm model files found in {search_dir}")
        raise SystemExit

    print("\nXCM model files:")
    for path in xcm_files:
        print(path.name)

    preferred = [path for path in xcm_files if "cflux" not in path.name.lower()]
    default_model = preferred[0].name if preferred else xcm_files[0].name
    model_name = prompt_with_completion(
        f"\nEnter model XCM file [{default_model}]: ",
        complete_xcm_file,
        default_model,
        [path.name for path in xcm_files],
    )

    selected_file = search_dir / Path(model_name).name

    if selected_file not in xcm_files:
        print("Invalid XCM file")
        raise SystemExit

    return selected_file.resolve()


def get_parameter_indices():
    model = xspec.AllModels(1)
    return set(range(1, model.nParameters + 1))


def set_parameter_value(parameter, value):
    values = list(parameter.values)
    values[0] = float(value)
    parameter.values = values


def parameter_state(parameter):
    return "frozen" if parameter.frozen else "free"


def clean_component_label(component_name):
    return re.sub(r"[^0-9A-Za-z_]+", "_", component_name).strip("_")


def get_component_parameter_labels(model):
    labels = {}
    next_index = 1

    try:
        component_names = list(model.componentNames)
    except Exception:
        return labels

    for component_name in component_names:
        try:
            component = getattr(model, component_name)
            parameter_names = list(component.parameterNames)
        except Exception:
            continue

        component_label = clean_component_label(component_name)

        for parameter_name in parameter_names:
            labels[next_index] = f"{component_label}_{parameter_name}"
            next_index += 1

    return labels


def make_parameter_label(index, parameter, component_labels, name_counts):
    parameter_name = parameter.name
    component_label = component_labels.get(index)

    if component_label and (parameter_name.lower() == "norm" or name_counts[parameter_name] > 1):
        return component_label

    return parameter_name


def model_parameter_rows():
    rows = []
    model = xspec.AllModels(1)
    component_labels = get_component_parameter_labels(model)
    name_counts = Counter(model(index).name for index in range(1, model.nParameters + 1))

    for index in range(1, model.nParameters + 1):
        parameter = model(index)
        rows.append(
            [
                index,
                make_parameter_label(index, parameter, component_labels, name_counts),
                float(parameter.values[0]),
                parameter_state(parameter),
            ]
        )

    return rows


def print_parameter_table(rows=None):
    if rows is None:
        rows = model_parameter_rows()

    print(f"{'#':<4} {'Parameter':<18} {'Value':<14} {'Status':<12}")
    print("-" * 52)

    for index, name, value, status in rows:
        print(f"{index:<4} {name:<18} {value:<14.6g} {status:<12}")


def capture_parameter_states():
    model = xspec.AllModels(1)
    states = []

    for index in range(1, model.nParameters + 1):
        parameter = model(index)
        states.append(
            {
                "index": index,
                "name": parameter.name,
                "value": float(parameter.values[0]),
                "frozen": bool(parameter.frozen),
            }
        )

    return states


def apply_parameter_states(states):
    model = xspec.AllModels(1)
    used_indices = set()

    for state in states:
        matches = [
            index
            for index in range(1, model.nParameters + 1)
            if index not in used_indices and model(index).name == state["name"]
        ]

        if not matches:
            continue

        index = matches[0]
        parameter = model(index)
        set_parameter_value(parameter, state["value"])
        parameter.frozen = state["frozen"]
        used_indices.add(index)


def parse_freeze_specs(text):
    text = text.strip()

    if not text or text.lower() in ["none", "no", "n"]:
        return []

    specs = []

    for token in text.replace(",", " ").split():
        if "=" in token:
            index_text, value_text = token.split("=", 1)
            specs.append((int(index_text), float(value_text)))
        else:
            specs.append((int(token), None))

    return specs


def prompt_global_freeze_specs():
    print("\nCurrent model parameters before cflux:")
    print_parameter_table()
    print("\nEnter parameter indices to freeze in every ObsID.")
    print("Example: 5 freezes parameter 5 at its current loaded-model value.")
    print("Use 5=2.6763 only if you want to force the same value for every ObsID.")

    while True:
        text = input("Freeze parameters for all ObsIDs [none]: ").strip()
        try:
            specs = parse_freeze_specs(text)
        except ValueError as exc:
            print(f"Invalid freeze selection: {exc}")
            continue

        available = get_parameter_indices()
        bad_indices = [index for index, _value in specs if index not in available]

        if bad_indices:
            print(f"Parameter index not found: {bad_indices[0]}")
            continue

        return specs


def apply_freeze_specs(freeze_specs):
    model = xspec.AllModels(1)

    for index, value in freeze_specs:
        parameter = model(index)
        if value is None:
            value = float(parameter.values[0])
        else:
            set_parameter_value(parameter, value)
        parameter.frozen = True
        print(f"Frozen {index}: {parameter.name} = {value}")


def split_known_absorbed_model(expression):
    compact = re.sub(r"\s+", "", expression)
    match = re.fullmatch(r"(TBabs\*edge)\*(.+)", compact, flags=re.IGNORECASE)

    if not match:
        return None

    return match.group(1), match.group(2)


def default_flux_model(base_expression, flux_type):
    base_expression = re.sub(r"\s+", "", base_expression)

    if flux_type == "absorbed_flux":
        return f"cflux({base_expression})"

    split_model = split_known_absorbed_model(base_expression)

    if split_model is not None:
        absorbers, emission = split_model
        return f"{absorbers}*cflux({emission})"

    return f"cflux({base_expression})"


def prompt_flux_configuration():
    flux_type = prompt_with_completion(
        "\nFlux type [absorbed_flux] (absorbed_flux/unabsorbed_flux/bolometric_flux): ",
        complete_flux_type,
        "absorbed_flux",
        flux_type_names,
    ).lower()

    if flux_type not in flux_type_names:
        print("Invalid flux type")
        raise SystemExit

    default_range = "0.01-200.0" if flux_type == "bolometric_flux" else "0.6-8.0"
    range_text = input(f"Flux energy range in keV [{default_range}]: ").strip() or default_range

    try:
        flux_energy_range = parse_energy_range(range_text)
    except ValueError as exc:
        print(f"Invalid flux energy range: {exc}")
        raise SystemExit

    log_flux_text = input("Initial lg10Flux value [-9.0]: ").strip() or "-9.0"

    try:
        initial_log_flux = float(log_flux_text)
    except ValueError:
        print("Invalid lg10Flux value")
        raise SystemExit

    return flux_type, flux_energy_range, initial_log_flux


def prompt_flux_type_only():
    flux_type = prompt_with_completion(
        "\nFlux type [absorbed_flux] (absorbed_flux/unabsorbed_flux/bolometric_flux): ",
        complete_flux_type,
        "absorbed_flux",
        flux_type_names,
    ).lower()

    if flux_type not in flux_type_names:
        print("Invalid flux type")
        raise SystemExit

    return flux_type


def set_cflux_parameters(flux_energy_range, initial_log_flux):
    model = xspec.AllModels(1)
    cflux_indices = {}

    for index in range(1, model.nParameters + 1):
        name = model(index).name

        if name in ["Emin", "Emax", "lg10Flux"] and name not in cflux_indices:
            cflux_indices[name] = index

    required = ["Emin", "Emax", "lg10Flux"]
    missing = [name for name in required if name not in cflux_indices]

    if missing:
        raise RuntimeError(f"cflux parameter not found after model edit: {missing[0]}")

    emin = model(cflux_indices["Emin"])
    emax = model(cflux_indices["Emax"])
    log_flux = model(cflux_indices["lg10Flux"])

    if flux_energy_range is not None:
        set_parameter_value(emin, flux_energy_range[0])
        set_parameter_value(emax, flux_energy_range[1])

    if initial_log_flux is not None:
        set_parameter_value(log_flux, initial_log_flux)

    emin.frozen = True
    emax.frozen = True
    log_flux.frozen = False

    return cflux_indices["lg10Flux"]


def convert_log_flux(log_value, lower_log, upper_log):
    flux = 10 ** log_value
    lower_flux = 10 ** lower_log
    upper_flux = 10 ** upper_log
    neg_err = flux - lower_flux
    pos_err = upper_flux - flux

    return flux, neg_err, pos_err, lower_flux, upper_flux


def calculate_flux_error(log_flux_index, error_delta=2.706):
    parameter = xspec.AllModels(1)(log_flux_index)

    try:
        xspec.Fit.error(f"{error_delta} {log_flux_index}")
    except Exception as exc:
        return {
            "status": f"error_failed:{exc}",
            "log_value": float(parameter.values[0]),
            "log_neg_err": None,
            "log_pos_err": None,
            "flux": 10 ** float(parameter.values[0]),
            "flux_neg_err": None,
            "flux_pos_err": None,
            "lower_flux": None,
            "upper_flux": None,
        }

    log_value = float(parameter.values[0])
    lower_log = float(parameter.error[0])
    upper_log = float(parameter.error[1])
    log_neg_err = log_value - lower_log
    log_pos_err = upper_log - log_value

    if (
        not math.isfinite(log_neg_err)
        or not math.isfinite(log_pos_err)
        or log_neg_err < 0
        or log_pos_err < 0
    ):
        status = "error_unconstrained"
        flux = 10 ** log_value
        return {
            "status": status,
            "log_value": log_value,
            "log_neg_err": None,
            "log_pos_err": None,
            "flux": flux,
            "flux_neg_err": None,
            "flux_pos_err": None,
            "lower_flux": None,
            "upper_flux": None,
        }

    flux, flux_neg_err, flux_pos_err, lower_flux, upper_flux = convert_log_flux(
        log_value,
        lower_log,
        upper_log,
    )

    return {
        "status": "ok",
        "log_value": log_value,
        "log_neg_err": log_neg_err,
        "log_pos_err": log_pos_err,
        "flux": flux,
        "flux_neg_err": flux_neg_err,
        "flux_pos_err": flux_pos_err,
        "lower_flux": lower_flux,
        "upper_flux": upper_flux,
    }


def value_or_na(value, fmt=".6g"):
    if value is None:
        return "N/A"

    return format(value, fmt)


def format_scaled_flux_report_line(flux_type, flux_result):
    flux = flux_result["flux"]

    if flux is None or not math.isfinite(flux) or flux == 0:
        return (
            f"{flux_type}: {value_or_na(flux, '.8e')}, "
            f"{value_or_na(flux_result['flux_neg_err'], '.8e')}, "
            f"{value_or_na(flux_result['flux_pos_err'], '.8e')}"
        )

    exponent = math.floor(math.log10(abs(flux)))
    scale = 10 ** exponent

    def scaled_value(value):
        if value is None:
            return "N/A"
        return f"{value / scale:.8f}"

    return (
        f"{flux_type} * e{exponent}: {scaled_value(flux)}, "
        f"{scaled_value(flux_result['flux_neg_err'])}, "
        f"{scaled_value(flux_result['flux_pos_err'])}"
    )


def print_flux_summary(obsid, source_pha, model_file, fit_energy_range, flux_type, flux_energy_range, flux_result):
    fit_stat = xspec.Fit.statistic
    dof = xspec.Fit.dof
    red_chi = fit_stat / dof if dof > 0 else 999

    print("\n" + "=" * 70)
    print(f"ObsID:             {obsid}")
    print(f"Spectrum:          {source_pha.name}")
    print(f"Base model file:   {model_file.name}")
    print(f"Flux type:         {flux_type}")
    fit_energy_text = format_energy_range(fit_energy_range)
    if fit_energy_range is not None:
        fit_energy_text = f"{fit_energy_text} keV"
    print(f"Fit energy range:  {fit_energy_text}")
    print(f"Flux energy range: {format_energy_range(flux_energy_range)} keV")
    print(f"Flux model:        {xspec.AllModels(1).expression}")
    print(f"Reduced Chi-sq:    {red_chi:.4f} ({fit_stat:.2f}/{dof})")
    print(
        "lg10Flux:          "
        f"{value_or_na(flux_result['log_value'])}, "
        f"-{value_or_na(flux_result['log_neg_err'])}, "
        f"+{value_or_na(flux_result['log_pos_err'])}"
    )
    print(
        "Flux:              "
        f"{value_or_na(flux_result['flux'], '.8e')}, "
        f"-{value_or_na(flux_result['flux_neg_err'], '.8e')}, "
        f"+{value_or_na(flux_result['flux_pos_err'], '.8e')}"
    )
    print(f"Status:            {flux_result['status']}")
    print("=" * 70)

    return fit_stat, dof, red_chi


def write_flux_report(
    report_path,
    obsid,
    source_pha,
    model_file,
    base_expression,
    fit_energy_range,
    flux_type,
    flux_energy_range,
    flux_result,
    fit_stat,
    dof,
    red_chi,
    freeze_specs,
):
    with report_path.open("w") as file:
        file.write(
            f"lg10Flux: {value_or_na(flux_result['log_value'])}, "
            f"{value_or_na(flux_result['log_neg_err'])}, "
            f"{value_or_na(flux_result['log_pos_err'])}\n"
        )
        file.write(f"{format_scaled_flux_report_line(flux_type, flux_result)}\n")


def make_output_base(flux_type, model_expression, flux_energy_range, date_str):
    model_name = safe_name(model_expression)
    energy_name = format_energy_range(flux_energy_range).replace("-", "_")
    return f"{flux_type}_{model_name}_{energy_name}keV_{date_str}"


def flux_model_file_label(model_expression):
    model_name = re.sub(r"\s+", "", model_expression)
    model_name = model_name.replace("(", "-").replace(")", "")
    model_name = model_name.replace("*", "-")
    model_name = re.sub(r"-+", "-", model_name).strip("-")
    return safe_name(model_name)


def make_xcm_output_base(output_prefix, model_expression, flux_energy_range, date_str):
    model_name = flux_model_file_label(model_expression)
    energy_name = format_energy_range(flux_energy_range).replace("-", "_")
    return f"{output_prefix}_{model_name}_{energy_name}keV_{date_str}"


def print_interactive_help():
    print("\nCommands:")
    print("  save                 write flux report/model and continue")
    print("  fit | refit          run XSPEC fit and recalculate lg10Flux errors")
    print("  errors               recalculate lg10Flux error")
    print("  show                 show current cflux model parameters")
    print("  freeze <i> <value>   freeze one current model parameter")
    print("  set <i> <value>      set one current model parameter")
    print("  ignore <range>       pass range to AllData(1).ignore")
    print("  notice <range>       pass range to AllData(1).notice")
    print("  q | skip | next      mark this ObsID failed and go to next ObsID")
    print("  quit | exit          stop the script")


def apply_set_or_freeze_command(command, freeze=False):
    parts = command.split()

    if len(parts) != 3:
        action = "freeze" if freeze else "set"
        print(f"Usage: {action} <parameter_index> <value>")
        return

    try:
        index = int(parts[1])
        value = float(parts[2])
        if index not in get_parameter_indices():
            raise ValueError(f"Parameter index not found: {index}")
    except ValueError as exc:
        print(f"Invalid command: {exc}")
        return

    parameter = xspec.AllModels(1)(index)
    set_parameter_value(parameter, value)

    if freeze:
        parameter.frozen = True
        print(f"Frozen {index}: {parameter.name} = {value}")
    else:
        print(f"Set {index}: {parameter.name} = {value}")


def run_flux_fit(
    obsid,
    source_pha,
    model_file,
    fit_energy_range,
    systematic,
    flux_type,
    flux_energy_range,
    initial_log_flux,
    freeze_specs,
    output_prefix=None,
    error_delta=2.706,
):
    date_str = datetime.now().strftime("%Y-%m-%d")
    original_cwd = Path.cwd()

    xspec.AllData.clear()
    xspec.AllModels.clear()
    xspec.Xset.chatter = 0
    xspec.Xset.logChatter = 0
    xspec.Fit.query = "yes"
    log_opened = False

    try:
        os.chdir(source_pha.parent)
        log_path = f"pyxspec_flux_{date_str}.log"
        if WRITE_LOGS:
            try:
                xspec.Xset.openLog(log_path)
                log_opened = True
            except Exception:
                print(f"Warning: could not open XSPEC log {log_path}")

        xspec.Xset.restore(str(model_file))

        if fit_energy_range is None:
            print("Using fit energy range saved in the model file")
        else:
            xspec.AllData.clear()
            xspec.AllData(source_pha.name)
            xspec.AllData.notice("all")
            xspec.AllData(1).ignore(f"**-{fit_energy_range[0]} {fit_energy_range[1]}-**")

        xspec.AllModels.setEnergies("0.01 200. 500 log")
        xspec.Fit.statMethod = "chi"
        xspec.AllModels.systematic = systematic

        if freeze_specs:
            apply_freeze_specs(freeze_specs)

        base_expression = xspec.AllModels(1).expression
        if "cflux" in base_expression.lower() and flux_energy_range is None and initial_log_flux is None:
            print("Using flux energy range and lg10Flux saved in the flux model file")
            log_flux_index = set_cflux_parameters(None, None)
            flux_energy_range = flux_energy_range_from_model(flux_energy_range)
        else:
            base_states = capture_parameter_states()
            default_model = default_flux_model(base_expression, flux_type)
            print(f"\nDefault {flux_type} model: {default_model}")
            flux_model_expression = input("Flux model expression [default above]: ").strip() or default_model

            xspec.AllModels += flux_model_expression
            apply_parameter_states(base_states)
            log_flux_index = set_cflux_parameters(flux_energy_range, initial_log_flux)

        try:
            xspec.Fit.perform()
        except Exception as exc:
            print(f"Fit raised an XSPEC error: {exc}")

        flux_result = calculate_flux_error(log_flux_index, error_delta=error_delta)
        fit_stat, dof, red_chi = print_flux_summary(
            obsid,
            source_pha,
            model_file,
            fit_energy_range,
            flux_type,
            flux_energy_range,
            flux_result,
        )
        print_parameter_table()
        print_interactive_help()

        while True:
            configure_completion(complete_fit_command)
            command = input("\nflux_fit> ").strip()
            command_lower = command.lower()

            if command_lower in ["", "help", "?"]:
                print_interactive_help()
                continue

            if command_lower in ["quit", "exit"]:
                raise KeyboardInterrupt

            if command_lower in ["q", "skip", "next"]:
                print(f"Marked {obsid} as failed and moving to next ObsID")
                return False, None

            if command_lower in ["fit", "refit"]:
                try:
                    xspec.Fit.perform()
                except Exception as exc:
                    print(f"Fit raised an XSPEC error: {exc}")
                flux_energy_range = flux_energy_range_from_model(flux_energy_range)
                flux_result = calculate_flux_error(log_flux_index, error_delta=error_delta)
                fit_stat, dof, red_chi = print_flux_summary(
                    obsid,
                    source_pha,
                    model_file,
                    fit_energy_range,
                    flux_type,
                    flux_energy_range,
                    flux_result,
                )
                continue

            if command_lower == "errors":
                flux_energy_range = flux_energy_range_from_model(flux_energy_range)
                flux_result = calculate_flux_error(log_flux_index, error_delta=error_delta)
                fit_stat, dof, red_chi = print_flux_summary(
                    obsid,
                    source_pha,
                    model_file,
                    fit_energy_range,
                    flux_type,
                    flux_energy_range,
                    flux_result,
                )
                continue

            if command_lower.startswith("freeze "):
                apply_set_or_freeze_command(command, freeze=True)
                print_parameter_table()
                continue

            if command_lower.startswith("set "):
                apply_set_or_freeze_command(command, freeze=False)
                print_parameter_table()
                continue

            if command_lower.startswith("ignore "):
                range_text = command.split(maxsplit=1)[1]
                xspec.AllData(1).ignore(range_text)
                print(f"Ignored: {range_text}")
                continue

            if command_lower.startswith("notice "):
                range_text = command.split(maxsplit=1)[1]
                xspec.AllData(1).notice(range_text)
                print(f"Noticed: {range_text}")
                continue

            if command_lower == "show":
                flux_energy_range = flux_energy_range_from_model(flux_energy_range)
                print_flux_summary(
                    obsid,
                    source_pha,
                    model_file,
                    fit_energy_range,
                    flux_type,
                    flux_energy_range,
                    flux_result,
                )
                print_parameter_table()
                continue

            if command_lower in ["save", "s"]:
                flux_energy_range = flux_energy_range_from_model(flux_energy_range)
                output_base = make_output_base(
                    flux_type,
                    xspec.AllModels(1).expression,
                    flux_energy_range,
                    date_str,
                )
                xcm_output_base = make_xcm_output_base(
                    output_prefix or flux_type,
                    xspec.AllModels(1).expression,
                    flux_energy_range,
                    date_str,
                )
                report_path = source_pha.parent / f"{output_base}_flux_error_report.txt"
                xcm_path = source_pha.parent / f"{xcm_output_base}.xcm"
                write_flux_report(
                    report_path,
                    obsid,
                    source_pha,
                    model_file,
                    base_expression,
                    fit_energy_range,
                    flux_type,
                    flux_energy_range,
                    flux_result,
                    fit_stat,
                    dof,
                    red_chi,
                    freeze_specs,
                )
                xspec.Xset.save(str(xcm_path))
                print(f"Saved flux report to {report_path}")
                print(f"Saved flux model to {xcm_path}")
                return True, report_path

            print("Unknown command. Type help for commands.")
    except Exception as exc:
        print(f"Flux fit failed for {obsid}: {exc}")
        return False, None
    except KeyboardInterrupt:
        print("\nStopping at user request")
        raise
    finally:
        if log_opened:
            try:
                xspec.Xset.closeLog()
            except Exception:
                pass
        os.chdir(original_cwd)


def find_log_flux_index():
    model = xspec.AllModels(1)

    for index in range(1, model.nParameters + 1):
        if model(index).name == "lg10Flux":
            return index

    raise RuntimeError("lg10Flux parameter not found in saved flux model")


def flux_energy_range_from_model(default_flux_energy_range):
    model = xspec.AllModels(1)
    emin = None
    emax = None

    for index in range(1, model.nParameters + 1):
        parameter = model(index)

        if parameter.name == "Emin" and emin is None:
            emin = float(parameter.values[0])
        elif parameter.name == "Emax" and emax is None:
            emax = float(parameter.values[0])

    if emin is None or emax is None:
        return default_flux_energy_range

    return emin, emax


def save_xcm_overwrite(xcm_path):
    tmp_xcm_path = xcm_path.with_name(f"{xcm_path.name}.tmp")

    if tmp_xcm_path.exists():
        tmp_xcm_path.unlink()

    xspec.Xset.save(str(tmp_xcm_path))
    os.replace(tmp_xcm_path, xcm_path)


def run_saved_flux_fit(
    obsid,
    source_pha,
    saved_xcm_file,
    systematic,
    flux_type,
    flux_energy_range,
    output_prefix,
    error_delta=2.706,
):
    date_str = datetime.now().strftime("%Y-%m-%d")
    original_cwd = Path.cwd()

    xspec.AllData.clear()
    xspec.AllModels.clear()
    xspec.Xset.chatter = 0
    xspec.Xset.logChatter = 0
    xspec.Fit.query = "yes"
    log_opened = False

    try:
        os.chdir(source_pha.parent)
        log_path = f"pyxspec_flux_manual_{date_str}.log"

        if WRITE_LOGS:
            try:
                xspec.Xset.openLog(log_path)
                log_opened = True
            except Exception:
                print(f"Warning: could not open XSPEC log {log_path}")

        xspec.Xset.restore(str(saved_xcm_file))
        xspec.AllModels.setEnergies("0.01 200. 500 log")
        xspec.Fit.statMethod = "chi"
        xspec.AllModels.systematic = systematic

        log_flux_index = find_log_flux_index()
        saved_flux_energy_range = flux_energy_range_from_model(flux_energy_range)

        try:
            xspec.Fit.perform()
        except Exception as exc:
            print(f"Fit raised an XSPEC error: {exc}")

        flux_result = calculate_flux_error(log_flux_index, error_delta=error_delta)
        fit_stat, dof, red_chi = print_flux_summary(
            obsid,
            source_pha,
            saved_xcm_file,
            None,
            flux_type,
            saved_flux_energy_range,
            flux_result,
        )
        print_parameter_table()
        print_interactive_help()

        while True:
            configure_completion(complete_fit_command)
            command = input("\nflux_fit> ").strip()
            command_lower = command.lower()

            if command_lower in ["", "help", "?"]:
                print_interactive_help()
                continue

            if command_lower in ["quit", "exit"]:
                raise KeyboardInterrupt

            if command_lower in ["q", "skip", "next"]:
                print(f"Marked {obsid} as failed and moving to next ObsID")
                return False, None

            if command_lower in ["fit", "refit"]:
                try:
                    xspec.Fit.perform()
                except Exception as exc:
                    print(f"Fit raised an XSPEC error: {exc}")
                saved_flux_energy_range = flux_energy_range_from_model(saved_flux_energy_range)
                flux_result = calculate_flux_error(log_flux_index, error_delta=error_delta)
                fit_stat, dof, red_chi = print_flux_summary(
                    obsid,
                    source_pha,
                    saved_xcm_file,
                    None,
                    flux_type,
                    saved_flux_energy_range,
                    flux_result,
                )
                continue

            if command_lower == "errors":
                saved_flux_energy_range = flux_energy_range_from_model(saved_flux_energy_range)
                flux_result = calculate_flux_error(log_flux_index, error_delta=error_delta)
                fit_stat, dof, red_chi = print_flux_summary(
                    obsid,
                    source_pha,
                    saved_xcm_file,
                    None,
                    flux_type,
                    saved_flux_energy_range,
                    flux_result,
                )
                continue

            if command_lower.startswith("freeze "):
                apply_set_or_freeze_command(command, freeze=True)
                print_parameter_table()
                continue

            if command_lower.startswith("set "):
                apply_set_or_freeze_command(command, freeze=False)
                print_parameter_table()
                continue

            if command_lower.startswith("ignore "):
                range_text = command.split(maxsplit=1)[1]
                xspec.AllData(1).ignore(range_text)
                print(f"Ignored: {range_text}")
                continue

            if command_lower.startswith("notice "):
                range_text = command.split(maxsplit=1)[1]
                xspec.AllData(1).notice(range_text)
                print(f"Noticed: {range_text}")
                continue

            if command_lower == "show":
                saved_flux_energy_range = flux_energy_range_from_model(saved_flux_energy_range)
                print_flux_summary(
                    obsid,
                    source_pha,
                    saved_xcm_file,
                    None,
                    flux_type,
                    saved_flux_energy_range,
                    flux_result,
                )
                print_parameter_table()
                continue

            if command_lower in ["save", "s"]:
                saved_flux_energy_range = flux_energy_range_from_model(saved_flux_energy_range)
                output_base = make_output_base(
                    flux_type,
                    xspec.AllModels(1).expression,
                    saved_flux_energy_range,
                    date_str,
                )
                xcm_output_base = make_xcm_output_base(
                    output_prefix or flux_type,
                    xspec.AllModels(1).expression,
                    saved_flux_energy_range,
                    date_str,
                )
                report_path = source_pha.parent / f"{output_base}_flux_error_report.txt"
                xcm_path = source_pha.parent / f"{xcm_output_base}.xcm"
                write_flux_report(
                    report_path,
                    obsid,
                    source_pha,
                    saved_xcm_file,
                    xspec.AllModels(1).expression,
                    None,
                    flux_type,
                    saved_flux_energy_range,
                    flux_result,
                    fit_stat,
                    dof,
                    red_chi,
                    [],
                )
                save_xcm_overwrite(xcm_path)
                print(f"Saved flux report to {report_path}")
                print(f"Saved flux model to {xcm_path}")
                return True, report_path

            print("Unknown command. Type help for commands.")
    except Exception as exc:
        print(f"Manual flux fit failed for {obsid}: {exc}")
        return False, None
    except KeyboardInterrupt:
        print("\nStopping at user request")
        raise
    finally:
        if log_opened:
            try:
                xspec.Xset.closeLog()
            except Exception:
                pass
        os.chdir(original_cwd)




def parse_report_content(content):
    param_counter = defaultdict(int)
    parsed_rows = []

    for line in content.splitlines():
        line = line.strip()

        if not line or ":" not in line:
            continue

        param_name, value = line.split(":", 1)
        param_name = param_name.strip()
        value = value.strip()

        if not param_name:
            continue

        param_counter[param_name] += 1

        if param_counter[param_name] > 1:
            row_name = f"{param_name}_{param_counter[param_name] - 1}"
        else:
            row_name = param_name

        parsed_rows.append((row_name, value))

    return parsed_rows


# Compatibility aliases for the existing final workflow code below.
flux_fit = sys.modules[__name__]
error_report = sys.modules[__name__]
DEFAULT_FINAL_FLUX_CSV = "Final_flux_report.csv"
SUCCESS_LOG_TEMPLATE = "Final_{flux_type}_flux_fit_success_obs.log"
FAILED_LOG_TEMPLATE = "Final_{flux_type}_flux_fit_failed_obs.log"
REFIT_SUCCESS_LOG_TEMPLATE = "Final_{flux_type}_flux_refit_success_obs.log"
REFIT_FAILED_LOG_TEMPLATE = "Final_{flux_type}_flux_refit_failed_obs.log"
REPORT_LIST_TEMPLATE = "Final_{flux_type}_flux_error_report_list.txt"
REFIT_REPORT_LIST_TEMPLATE = "Final_{flux_type}_flux_refit_error_report_list.txt"
TERMINAL_LOG = "Final_flux_fit_terminal_output.log"
SCRIPT_DIR = Path(__file__).resolve().parent
WRITE_LOGS = True
SCALED_FLUX_ROW_RE = re.compile(r"^(?P<name>.+?)\s*\*\s*e(?P<exponent>[+-]?\d+)$")
SCALED_FLUX_UNDERSCORE_ROW_RE = re.compile(r"^(?P<name>.+)_e(?P<exponent>[+-]?\d+)$")
CFLUX_TARGET_RE = re.compile(r"(?:^|[+_.-])cflux[+_.-]+(?P<component>[A-Za-z][A-Za-z0-9]*)")
COMPONENT_FLUX_NAMES = {
    "diskbb": "diskflux",
    "diskpbb": "diskflux",
    "ezdiskbb": "diskflux",
    "disk": "diskflux",
    "bbodyrad": "bbodyradflux",
    "bbody": "bbodyflux",
}
ABSORBER_COMPONENTS = {
    "tbabs",
    "tbnew",
    "phabs",
    "vphabs",
    "wabs",
    "edge",
    "pcfabs",
    "zxipcf",
}


def yes_no(prompt, default=True):
    default_text = "yes" if default else "no"
    value = input(f"{prompt} [{default_text}]: ").strip().lower()

    if not value:
        return default

    return value in ["y", "yes", "1", "true"]


def prompt_write_logs():
    return (input("Write log files? y/n [n]: ").strip().lower() or "n") in {"y", "yes"}


def prompt_error_delta():
    value = input("XSPEC error delta statistic [2.706]: ").strip() or "2.706"

    try:
        error_delta = float(value)
    except ValueError:
        print("Invalid error delta statistic")
        raise SystemExit

    if error_delta <= 0:
        print("Error delta statistic must be positive")
        raise SystemExit

    return error_delta


def prompt_mode():
    value = input("\nRun mode [general] (general/refit): ").strip().lower()

    if not value:
        return "general"

    if value in ["g", "general", "first", "normal"]:
        return "general"

    if value in ["r", "refit", "bad", "wrong"]:
        return "refit"

    print("Invalid mode. Use general or refit.")
    raise SystemExit


def prompt_final_csv_path():
    value = input(f"Final flux CSV file [{DEFAULT_FINAL_FLUX_CSV}]: ").strip()

    if not value:
        value = DEFAULT_FINAL_FLUX_CSV

    return Path(value)


def refit_csv_path(csv_path):
    return csv_path.with_name(f"{csv_path.stem}_refit{csv_path.suffix or '.csv'}")


def read_flux_csv(path):
    if not path.is_file():
        return OrderedDict(), []

    with path.open(newline="") as csv_file:
        reader = csv.reader(csv_file, delimiter="\t")
        rows = list(reader)

    if not rows:
        return OrderedDict(), []

    obsids = rows[0][1:]
    data = OrderedDict()

    for row in rows[1:]:
        if not row:
            continue

        param_name = row[0]
        values = {}

        for index, obsid in enumerate(obsids, start=1):
            values[obsid] = row[index] if index < len(row) else ""

        data[param_name] = values

    return data, obsids


def write_flux_data_csv(path, data, obsids):
    with path.open("w", newline="") as csv_file:
        writer = csv.writer(csv_file, delimiter="\t")
        writer.writerow([" "] + obsids)

        for param_name, values_by_obsid in data.items():
            writer.writerow([param_name] + [values_by_obsid.get(obsid, "") for obsid in obsids])


def unique_obsids(obsids):
    unique = []

    for obsid in obsids:
        if obsid not in unique:
            unique.append(obsid)

    return unique


def select_observations(observations):
    flux_fit.obsid_names = [obs.name for obs in observations]

    print("\nObsIDs:")
    print("all")
    for name in flux_fit.obsid_names:
        print(name)

    selected_obsid_input = flux_fit.prompt_with_completion(
        "\nObsID(s), spaces or ranges [all]: ",
        flux_fit.complete_obsid,
        "all",
    )

    if selected_obsid_input == "all":
        return observations

    selected_names = flux_fit.expand_obsid_selection(selected_obsid_input, flux_fit.obsid_names)
    return [obs for obs in observations if obs.name in selected_names]


def select_refit_observations(observations, flux_type):
    available_obsids = [obs.name for obs in observations]

    flux_fit.obsid_names = available_obsids

    print("Enter ObsIDs manually. Use spaces, all, or ranges like 5050450102-5050450106.")
    selected_obsid_input = flux_fit.prompt_with_completion(
        "\nWrong ObsID(s) to refit: ",
        flux_fit.complete_obsid,
        "",
    )

    if not selected_obsid_input:
        print("No ObsIDs selected for refit")
        raise SystemExit

    if selected_obsid_input == "all":
        selected_names = available_obsids
    else:
        selected_names = flux_fit.expand_obsid_selection(selected_obsid_input, available_obsids)

    return [obs for obs in observations if obs.name in selected_names]


def select_spectra_location(selected_observations):
    flux_fit.standard_folders = flux_fit.get_standard_folders(selected_observations)

    if not flux_fit.standard_folders:
        print("No standard folders found")
        raise SystemExit

    print("\nStandard folders:")
    for folder_path in flux_fit.get_standard_paths(selected_observations):
        print(folder_path)

    default_folder = "products" if "products" in flux_fit.standard_folders else flux_fit.standard_folders[0]
    folder_name = flux_fit.prompt_with_completion(
        f"\nEnter folder name [{default_folder}]: ",
        flux_fit.complete_folder,
        default_folder,
        flux_fit.standard_folders,
    )

    if folder_name not in flux_fit.standard_folders:
        print("Invalid folder name")
        raise SystemExit

    flux_fit.standard_subfolders = flux_fit.get_standard_subfolders(
        selected_observations,
        folder_name,
    )
    default_subfolder = "spectra" if "spectra" in flux_fit.standard_subfolders else "."
    subfolder_name = flux_fit.prompt_with_completion(
        f"Enter subfolder name [{default_subfolder}]: ",
        flux_fit.complete_subfolder,
        default_subfolder,
        ["."] + flux_fit.standard_subfolders,
    )

    if subfolder_name != "." and subfolder_name not in flux_fit.standard_subfolders:
        print("Invalid subfolder name")
        raise SystemExit

    return folder_name, subfolder_name


def spectra_dir_for_obs(obs, folder_name, subfolder_name):
    work_dir = obs / folder_name
    return work_dir if subfolder_name == "." else work_dir / subfolder_name


def spectral_fit_xcm_candidates(spectra_dir):
    return sorted(
        path
        for path in spectra_dir.glob("*.xcm")
        if "cflux" not in path.name.lower()
        and not path.name.endswith("_load.xcm")
    )


def latest_spectral_fit_xcm(spectra_dir):
    candidates = spectral_fit_xcm_candidates(spectra_dir)

    if not candidates:
        return None

    return max(candidates, key=lambda path: path.stat().st_mtime)


def get_common_model_default(selected_observations, folder_name, subfolder_name):
    names = []

    for obs in selected_observations:
        spectra_dir = spectra_dir_for_obs(obs, folder_name, subfolder_name)
        latest_model = latest_spectral_fit_xcm(spectra_dir)

        if latest_model is not None:
            names.append(latest_model.name)

    if not names:
        return ""

    return Counter(names).most_common(1)[0][0]


def prompt_model_name_once(selected_observations, folder_name, subfolder_name):
    default_model = get_common_model_default(
        selected_observations,
        folder_name,
        subfolder_name,
    )

    if default_model:
        print(f"\nDefault spectral-fit model file: {default_model}")
    else:
        print("\nNo saved spectral-fit .xcm model found for the selected ObsIDs.")

    model_name = input(f"Enter saved spectral-fit XCM filename [{default_model}]: ").strip()

    if not model_name:
        model_name = default_model

    if not model_name:
        print("No model filename selected")
        raise SystemExit

    return Path(model_name).name


def resolve_obs_model_file(spectra_dir, model_name):
    selected_model = spectra_dir / model_name

    if selected_model.is_file():
        return selected_model.resolve()

    fallback_model = latest_spectral_fit_xcm(spectra_dir)

    if fallback_model is not None:
        print(f"Model {model_name} not found; using {fallback_model.name}")
        return fallback_model.resolve()

    print(f"No saved spectral-fit .xcm model found in {spectra_dir}")
    return None


def select_fit_settings():
    print("\nUsing the fit energy range saved in each ObsID model file")
    systematic_text = input("Enter systematic [0.005]: ").strip() or "0.005"

    try:
        systematic = float(systematic_text)
    except ValueError:
        print("Invalid systematic value")
        raise SystemExit

    flux_type, flux_energy_range, initial_log_flux = flux_fit.prompt_flux_configuration()

    return None, systematic, flux_type, flux_energy_range, initial_log_flux


def select_refit_settings():
    print("\nRefit mode: using flux energy range and lg10Flux saved in each flux-fit .xcm file")
    systematic_text = input("Enter systematic [0.005]: ").strip() or "0.005"

    try:
        systematic = float(systematic_text)
    except ValueError:
        print("Invalid systematic value")
        raise SystemExit

    flux_type = flux_fit.prompt_flux_type_only()

    return None, systematic, flux_type, None, None


def default_flux_model_preview(first_source_pha, first_model_file, flux_type):
    original_cwd = Path.cwd()

    try:
        os.chdir(first_source_pha.parent)
        flux_fit.xspec.AllData.clear()
        flux_fit.xspec.AllModels.clear()
        flux_fit.xspec.Xset.chatter = 0
        flux_fit.xspec.Xset.restore(str(first_model_file))
        base_expression = flux_fit.xspec.AllModels(1).expression
        return flux_fit.default_flux_model(base_expression, flux_type)
    finally:
        os.chdir(original_cwd)


def prompt_flux_model_expression(default_flux_model):
    print("\nFlux model expression override:")
    print("Press Enter to use the automatic default for each ObsID.")

    if default_flux_model:
        value = input(f"Flux model expression [{default_flux_model}]: ").strip()
    else:
        value = input("Flux model expression [auto default]: ").strip()

    return value or None


def load_freeze_specs(first_source_pha, first_model_file):
    original_cwd = Path.cwd()

    try:
        os.chdir(first_source_pha.parent)
        flux_fit.xspec.AllData.clear()
        flux_fit.xspec.AllModels.clear()
        flux_fit.xspec.Xset.chatter = 0
        flux_fit.xspec.Xset.restore(str(first_model_file))
        return flux_fit.prompt_global_freeze_specs()
    finally:
        os.chdir(original_cwd)


def make_automated_input(flux_model_expression):
    def automated_input(prompt=""):
        if prompt.startswith("Flux model expression"):
            return flux_model_expression or ""

        if prompt.startswith("\nflux_fit>") or prompt.startswith("flux_fit>"):
            return "save"

        return ""

    return automated_input


def run_one_flux_fit(
    obs,
    folder_name,
    subfolder_name,
    model_name,
    fit_energy_range,
    systematic,
    flux_type,
    flux_energy_range,
    initial_log_flux,
    freeze_specs,
    automated,
    flux_model_expression,
    output_prefix,
    error_delta,
    use_saved_flux_model=False,
):
    spectra_dir = spectra_dir_for_obs(obs, folder_name, subfolder_name)

    print(f"\nCalculating flux in {spectra_dir}")
    source_pha = flux_fit.find_source_spectrum(spectra_dir)

    if source_pha is None:
        return False, None

    if use_saved_flux_model:
        model_file = latest_saved_flux_xcm(spectra_dir, output_prefix)

        if model_file is None:
            print(f"No saved flux-fit .xcm found in {spectra_dir}")
            return False, None

        print(f"Using saved flux model: {model_file.name}")
    else:
        model_file = resolve_obs_model_file(spectra_dir, model_name)

    if model_file is None:
        return False, None

    try:
        if automated:
            with patch("builtins.input", side_effect=make_automated_input(flux_model_expression)):
                return flux_fit.run_flux_fit(
                    obs.name,
                    source_pha.resolve(),
                    model_file,
                    fit_energy_range,
                    systematic,
                    flux_type,
                    flux_energy_range,
                    initial_log_flux,
                    freeze_specs,
                    output_prefix=output_prefix,
                    error_delta=error_delta,
                )

        return flux_fit.run_flux_fit(
            obs.name,
            source_pha.resolve(),
            model_file,
            fit_energy_range,
            systematic,
            flux_type,
            flux_energy_range,
            initial_log_flux,
            freeze_specs,
            output_prefix=output_prefix,
            error_delta=error_delta,
        )
    except KeyboardInterrupt:
        raise
    except Exception as exc:
        print(f"Flux fit crashed for {obs.name}: {exc}")
        return False, None


def latest_saved_flux_xcm(spectra_dir, output_prefix):
    candidates = []

    if output_prefix:
        candidates.extend(spectra_dir.glob(f"{output_prefix}_*.xcm"))

    candidates.extend(spectra_dir.glob("*cflux*.xcm"))
    unique_candidates = sorted(
        {
            path.resolve()
            for path in candidates
            if path.is_file() and not path.name.endswith("_load.xcm")
        }
    )

    if not unique_candidates:
        return None

    return max(unique_candidates, key=lambda path: path.stat().st_mtime)


def manually_check_failed_obsids(
    selected_observations,
    folder_name,
    subfolder_name,
    systematic,
    flux_type,
    flux_energy_range,
    output_prefix,
    error_delta,
    success_log,
    failure_log,
):
    if not failure_log:
        return success_log, failure_log

    print("\nFailed ObsIDs where fit/errors did not complete:")
    for obsid in failure_log:
        print(obsid)

    manual_check = (input("\nManually check failed ObsIDs? y/n [n]: ").strip().lower() or "n").startswith("y")

    if not manual_check:
        return success_log, failure_log

    obs_by_name = {obs.name: obs for obs in selected_observations}
    failed_obsids = [obsid for obsid in failure_log if obsid in obs_by_name]

    if not failed_obsids:
        return success_log, failure_log

    flux_fit.obsid_names = failed_obsids
    selected_input = flux_fit.prompt_with_completion(
        "Failed ObsID(s) to manually check [all]: ",
        flux_fit.complete_obsid,
        "all",
    )

    if selected_input == "all":
        manual_obsids = failed_obsids
    else:
        manual_obsids = flux_fit.expand_obsid_selection(selected_input, failed_obsids)

    for obsid in manual_obsids:
        obs = obs_by_name[obsid]
        spectra_dir = spectra_dir_for_obs(obs, folder_name, subfolder_name)
        print(f"\nManual flux check in {spectra_dir}")
        source_pha = flux_fit.find_source_spectrum(spectra_dir)

        if source_pha is None:
            continue

        saved_xcm_file = latest_saved_flux_xcm(spectra_dir, output_prefix)

        if saved_xcm_file is None:
            print(f"No saved flux-fit .xcm found in {spectra_dir}")
            continue

        print(f"Loading saved flux model: {saved_xcm_file.name}")
        saved, _report_path = flux_fit.run_saved_flux_fit(
            obsid,
            source_pha.resolve(),
            saved_xcm_file,
            systematic,
            flux_type,
            flux_energy_range,
            output_prefix,
            error_delta=error_delta,
        )

        if saved:
            if obsid not in success_log:
                success_log.append(obsid)
            failure_log = [failed_obsid for failed_obsid in failure_log if failed_obsid != obsid]

    return success_log, failure_log


def flux_value_needs_manual_check(value):
    text = str(value).strip().lower()

    if not text:
        return False

    return any(
        token in text
        for token in ["n/a", "error", "failed", "unconstrained"]
    )


def flux_obsids_for_manual_check(reports_by_obsid):
    obsids = []

    for obsid, report_rows in reports_by_obsid.items():
        for value in report_rows.values():
            if flux_value_needs_manual_check(value):
                obsids.append(obsid)
                break

    return obsids


def manually_check_flux_error_obsids(
    selected_observations,
    folder_name,
    subfolder_name,
    systematic,
    flux_type,
    flux_energy_range,
    output_prefix,
    error_delta,
    reports_by_obsid,
    success_log,
    failure_log,
):
    problem_obsids = flux_obsids_for_manual_check(reports_by_obsid)

    if not problem_obsids:
        return success_log, failure_log

    print("\nObsIDs with missing/invalid flux errors:")
    for obsid in problem_obsids:
        print(obsid)

    return success_log, failure_log


def latest_flux_report(spectra_dir, flux_type):
    reports = sorted(spectra_dir.glob(f"{flux_type}_*_flux_error_report.txt"))

    if not reports:
        return None

    return max(reports, key=lambda path: path.stat().st_mtime)


def parse_scaled_flux_row_name(param_name):
    match = SCALED_FLUX_ROW_RE.match(param_name)

    if match is None:
        match = SCALED_FLUX_UNDERSCORE_ROW_RE.match(param_name)

    if match is None:
        return None

    return match.group("name").strip(), int(match.group("exponent"))


def format_scaled_flux_row_name(flux_name, exponent):
    return f"{flux_name}_e{exponent}"


def csv_flux_row_base(csv_path):
    return safe_name(Path(csv_path).stem).replace("-", "_")


def component_flux_name_from_report_path(report_path):
    match = CFLUX_TARGET_RE.search(report_path.stem)

    if match is None:
        return None

    component = match.group("component").lower()

    if component in ABSORBER_COMPONENTS:
        return None

    return COMPONENT_FLUX_NAMES.get(component, f"{component}flux")


def normalize_report_param_name(param_name, report_path):
    parsed_flux_name = parse_scaled_flux_row_name(param_name)

    if parsed_flux_name is None:
        return param_name

    flux_name, exponent = parsed_flux_name

    component_flux_name = component_flux_name_from_report_path(report_path)

    if component_flux_name is not None:
        flux_name = component_flux_name

    return format_scaled_flux_row_name(flux_name, exponent)


def parse_first_number(value):
    if not value:
        return None

    first_value = value.split(",", 1)[0].strip()

    if not first_value or first_value.upper() == "N/A":
        return None

    try:
        number = float(first_value)
    except ValueError:
        return None

    if not math.isfinite(number):
        return None

    return number


def choose_flux_exponent(flux_values):
    absolute_values = [
        abs(value * (10 ** exponent))
        for value, exponent in flux_values
        if value is not None
    ]

    if not absolute_values:
        return max(exponent for _value, exponent in flux_values)

    largest_value = max(absolute_values)

    if largest_value == 0:
        return max(exponent for _value, exponent in flux_values)

    return math.floor(math.log10(largest_value))


def rescale_flux_cell(value, source_exponent, target_exponent):
    if not value:
        return value

    scale = 10 ** (source_exponent - target_exponent)
    scaled_parts = []

    for part in value.split(","):
        stripped_part = part.strip()

        if not stripped_part or stripped_part.upper() == "N/A":
            scaled_parts.append(stripped_part)
            continue

        try:
            number = float(stripped_part)
        except ValueError:
            scaled_parts.append(stripped_part)
            continue

        if math.isfinite(number):
            scaled_parts.append(f"{number * scale:.8f}")
        else:
            scaled_parts.append(stripped_part)

    return ", ".join(scaled_parts)


def get_scaled_flux_cell(parsed_rows, flux_name, target_exponent):
    for param_name, value in parsed_rows.items():
        parsed_flux_name = parse_scaled_flux_row_name(param_name)

        if parsed_flux_name is None:
            continue

        current_flux_name, source_exponent = parsed_flux_name

        if current_flux_name == flux_name:
            return rescale_flux_cell(value, source_exponent, target_exponent)

    return ""


def matching_scaled_flux_row_name(data, flux_name):
    for param_name in data:
        parsed_flux_name = parse_scaled_flux_row_name(param_name)

        if parsed_flux_name is None:
            continue

        current_flux_name, _exponent = parsed_flux_name

        if current_flux_name == flux_name:
            return param_name

    return None


def first_scaled_flux_row_name(data):
    for param_name in data:
        if parse_scaled_flux_row_name(param_name) is not None:
            return param_name

    return None


def merge_flux_report_data(existing_data, existing_obsids, reports_by_obsid, fitted_obsids, flux_row_base=None):
    merged = OrderedDict()

    for param_name, values_by_obsid in existing_data.items():
        merged[param_name] = dict(values_by_obsid)

    obsids = []
    for obsid in existing_obsids:
        if obsid not in obsids:
            obsids.append(obsid)

    for obsid, report_rows in reports_by_obsid.items():
        if obsid not in obsids:
            obsids.append(obsid)

        for param_name, new_value in report_rows.items():
            target_param_name = param_name
            target_value = new_value
            parsed_flux_name = parse_scaled_flux_row_name(param_name)

            if parsed_flux_name is not None:
                flux_name, source_exponent = parsed_flux_name
                existing_flux_row = matching_scaled_flux_row_name(merged, flux_name)

                if existing_flux_row is None:
                    existing_flux_row = first_scaled_flux_row_name(merged)

                if existing_flux_row is not None:
                    _target_flux_name, target_exponent = parse_scaled_flux_row_name(existing_flux_row)
                    target_param_name = existing_flux_row
                    target_value = rescale_flux_cell(new_value, source_exponent, target_exponent)
                elif flux_row_base is not None:
                    target_param_name = format_scaled_flux_row_name(flux_row_base, source_exponent)

            if target_param_name not in merged:
                merged[target_param_name] = {}

            merged[target_param_name][obsid] = target_value

    return merged, obsids


def collect_flux_reports(observations, folder_name, subfolder_name, flux_type):
    reports_by_obsid = OrderedDict()
    report_paths = []

    for obs in observations:
        spectra_dir = spectra_dir_for_obs(obs, folder_name, subfolder_name)
        report_path = latest_flux_report(spectra_dir, flux_type)

        if report_path is None:
            reports_by_obsid[obs.name] = OrderedDict()
            continue

        reports_by_obsid[obs.name] = OrderedDict(
            (
                normalize_report_param_name(param_name, report_path),
                value,
            )
            for param_name, value in error_report.parse_report_content(report_path.read_text())
        )
        report_paths.append(report_path.resolve())

    return reports_by_obsid, report_paths


def write_flux_csv(csv_path, reports_by_obsid):
    row_order = []
    regular_parameter_names = []
    flux_values_by_name = OrderedDict()
    flux_row_base = csv_flux_row_base(csv_path)

    for _obsid, parsed_rows in reports_by_obsid.items():
        for param_name, value in parsed_rows.items():
            parsed_flux_name = parse_scaled_flux_row_name(param_name)

            if parsed_flux_name is None:
                row_key = ("regular", param_name)

                if param_name not in regular_parameter_names:
                    regular_parameter_names.append(param_name)
                    row_order.append(row_key)

                continue

            flux_name, exponent = parsed_flux_name
            row_key = ("flux", flux_name)

            if flux_name not in flux_values_by_name:
                flux_values_by_name[flux_name] = []
                row_order.append(row_key)

            flux_values_by_name[flux_name].append((parse_first_number(value), exponent))

    flux_exponents = {
        flux_name: choose_flux_exponent(flux_values)
        for flux_name, flux_values in flux_values_by_name.items()
    }

    with csv_path.open("w", newline="") as csv_file:
        writer = csv.writer(csv_file, delimiter="\t")
        writer.writerow([" "] + list(reports_by_obsid.keys()))

        for row_type, row_name in row_order:
            if row_type == "regular":
                writer.writerow(
                    [row_name]
                    + [
                        parsed_rows.get(row_name, "")
                        for _obsid, parsed_rows in reports_by_obsid.items()
                    ]
                )
                continue

            exponent = flux_exponents[row_name]
            writer.writerow(
                [format_scaled_flux_row_name(flux_row_base, exponent)]
                + [
                    get_scaled_flux_cell(parsed_rows, row_name, exponent)
                    for _obsid, parsed_rows in reports_by_obsid.items()
                ]
            )


def write_report_list(path, report_paths):
    with path.open("w") as file:
        for report_path in report_paths:
            file.write(f"{report_path}\n")


def find_first_usable_model(selected_observations, folder_name, subfolder_name, model_name):
    first_source_pha = None
    first_model_file = None

    for obs in selected_observations:
        spectra_dir = spectra_dir_for_obs(obs, folder_name, subfolder_name)
        source_pha = flux_fit.find_source_spectrum(spectra_dir)
        model_file = resolve_obs_model_file(spectra_dir, model_name)

        if source_pha is not None and model_file is not None:
            first_source_pha = source_pha.resolve()
            first_model_file = model_file
            break

    if first_source_pha is None or first_model_file is None:
        print("No usable ObsID found for freeze-parameter setup")
        raise SystemExit

    return first_source_pha, first_model_file


def run_general_mode(observations):
    selected_observations = select_observations(observations)
    folder_name, subfolder_name = select_spectra_location(selected_observations)
    model_name = prompt_model_name_once(selected_observations, folder_name, subfolder_name)
    fit_energy_range, systematic, flux_type, flux_energy_range, initial_log_flux = select_fit_settings()
    error_delta = prompt_error_delta()
    first_source_pha, first_model_file = find_first_usable_model(
        selected_observations,
        folder_name,
        subfolder_name,
        model_name,
    )
    default_flux_model = default_flux_model_preview(
        first_source_pha,
        first_model_file,
        flux_type,
    )
    flux_model_expression = prompt_flux_model_expression(default_flux_model)
    final_csv_path = prompt_final_csv_path()
    output_prefix = csv_flux_row_base(final_csv_path)
    automated = yes_no("\nAutomate flux fit, save, and move to next ObsID?", default=True)
    freeze_specs = load_freeze_specs(first_source_pha, first_model_file)

    success_log = []
    failure_log = []

    for obs in selected_observations:
        saved, _report_path = run_one_flux_fit(
            obs,
            folder_name,
            subfolder_name,
            model_name,
            fit_energy_range,
            systematic,
            flux_type,
            flux_energy_range,
            initial_log_flux,
            freeze_specs,
            automated,
            flux_model_expression,
            output_prefix,
            error_delta,
        )

        if saved:
            success_log.append(obs.name)
        else:
            failure_log.append(obs.name)

    success_log, failure_log = manually_check_failed_obsids(
        selected_observations,
        folder_name,
        subfolder_name,
        systematic,
        flux_type,
        flux_energy_range,
        output_prefix,
        error_delta,
        success_log,
        failure_log,
    )

    reports_by_obsid, report_paths = collect_flux_reports(
        selected_observations,
        folder_name,
        subfolder_name,
        flux_type,
    )
    success_log, failure_log = manually_check_flux_error_obsids(
        selected_observations,
        folder_name,
        subfolder_name,
        systematic,
        flux_type,
        flux_energy_range,
        output_prefix,
        error_delta,
        reports_by_obsid,
        success_log,
        failure_log,
    )
    reports_by_obsid, report_paths = collect_flux_reports(
        selected_observations,
        folder_name,
        subfolder_name,
        flux_type,
    )
    write_flux_csv(final_csv_path, reports_by_obsid)

    success_log_file = SUCCESS_LOG_TEMPLATE.format(flux_type=flux_type)
    failure_log_file = FAILED_LOG_TEMPLATE.format(flux_type=flux_type)
    report_list_file = REPORT_LIST_TEMPLATE.format(flux_type=flux_type)

    if WRITE_LOGS:
        with open(success_log_file, "w") as file:
            for obsid in success_log:
                file.write(f"{obsid}\n")

        with open(failure_log_file, "w") as file:
            for obsid in failure_log:
                file.write(f"{obsid}\n")

        write_report_list(Path(report_list_file), report_paths)

    print(f"\nFinal flux CSV written to: {final_csv_path}")
    print(f"Flux reports combined: {len(report_paths)}")
    print(f"Successful flux fits: {len(success_log)}")
    print(f"Failed flux fits: {len(failure_log)}")
    if WRITE_LOGS:
        print(f"Saved successful ObsID log: {success_log_file}")
        print(f"Saved failed ObsID log: {failure_log_file}")
        print(f"Saved flux report list: {report_list_file}")
    else:
        print("Log files were not written")


def run_refit_mode(observations):
    fit_energy_range, systematic, flux_type, flux_energy_range, initial_log_flux = select_refit_settings()
    error_delta = prompt_error_delta()
    selected_observations = select_refit_observations(observations, flux_type)
    folder_name, subfolder_name = select_spectra_location(selected_observations)
    model_name = prompt_model_name_once(selected_observations, folder_name, subfolder_name)
    final_csv_path = prompt_final_csv_path()
    output_prefix = csv_flux_row_base(final_csv_path)
    automated = yes_no("\nAutomate flux refit, save, and move to next ObsID?", default=True)
    freeze_specs = []

    success_log = []
    failure_log = []

    for obs in selected_observations:
        saved, _report_path = run_one_flux_fit(
            obs,
            folder_name,
            subfolder_name,
            model_name,
            fit_energy_range,
            systematic,
            flux_type,
            flux_energy_range,
            initial_log_flux,
            freeze_specs,
            automated,
            None,
            output_prefix,
            error_delta,
            use_saved_flux_model=True,
        )

        if saved:
            success_log.append(obs.name)
        else:
            failure_log.append(obs.name)

    success_log, failure_log = manually_check_failed_obsids(
        selected_observations,
        folder_name,
        subfolder_name,
        systematic,
        flux_type,
        flux_energy_range,
        output_prefix,
        error_delta,
        success_log,
        failure_log,
    )

    reports_by_obsid, report_paths = collect_flux_reports(
        selected_observations,
        folder_name,
        subfolder_name,
        flux_type,
    )
    success_log, failure_log = manually_check_flux_error_obsids(
        selected_observations,
        folder_name,
        subfolder_name,
        systematic,
        flux_type,
        flux_energy_range,
        output_prefix,
        error_delta,
        reports_by_obsid,
        success_log,
        failure_log,
    )
    reports_by_obsid, report_paths = collect_flux_reports(
        selected_observations,
        folder_name,
        subfolder_name,
        flux_type,
    )
    existing_data, existing_obsids = read_flux_csv(final_csv_path)
    merged_data, merged_obsids = merge_flux_report_data(
        existing_data,
        existing_obsids,
        reports_by_obsid,
        set(success_log),
        flux_row_base=csv_flux_row_base(final_csv_path),
    )
    output_csv_path = refit_csv_path(final_csv_path)
    write_flux_data_csv(output_csv_path, merged_data, merged_obsids)

    success_log_file = REFIT_SUCCESS_LOG_TEMPLATE.format(flux_type=flux_type)
    failure_log_file = REFIT_FAILED_LOG_TEMPLATE.format(flux_type=flux_type)
    report_list_file = REFIT_REPORT_LIST_TEMPLATE.format(flux_type=flux_type)

    if WRITE_LOGS:
        with open(success_log_file, "w") as file:
            for obsid in success_log:
                file.write(f"{obsid}\n")

        with open(failure_log_file, "w") as file:
            for obsid in failure_log:
                file.write(f"{obsid}\n")

        write_report_list(Path(report_list_file), report_paths)

    print(f"\nRefit flux CSV written to: {output_csv_path}")
    print(f"Original final flux CSV left unchanged: {final_csv_path}")
    print(f"Flux reports combined: {len(report_paths)}")
    print(f"Successful flux refits: {len(success_log)}")
    print(f"Failed flux refits: {len(failure_log)}")
    if WRITE_LOGS:
        print(f"Saved refit successful ObsID log: {success_log_file}")
        print(f"Saved refit failed ObsID log: {failure_log_file}")
        print(f"Saved refit flux report list: {report_list_file}")
    else:
        print("Log files were not written")


def main():
    if len(sys.argv) > 1:
        list_file = sys.argv[1]
    else:
        list_file = flux_fit.prompt_with_completion(
            "ObsID list file [obs_list.txt]: ",
            flux_fit.complete_list_file,
            "obs_list.txt",
            flux_fit.get_list_file_candidates(),
        )

    observations = flux_fit.get_observations_from_list(list_file)

    if not observations:
        print("No observation folders found")
        raise SystemExit

    print("\n==================================================")
    print("             Final Automated Flux Fitter          ")
    print("==================================================")

    mode = prompt_mode()

    if mode == "refit":
        run_refit_mode(observations)
    else:
        run_general_mode(observations)


if __name__ == "__main__":
    os.chdir(SCRIPT_DIR)
    WRITE_LOGS = prompt_write_logs()
    terminal_log = Path(TERMINAL_LOG).resolve()
    original_stdout = sys.stdout
    original_stderr = sys.stderr

    if WRITE_LOGS:
        with terminal_log.open("w") as log_file:
            sys.stdout = flux_fit.TeeStream(original_stdout, log_file)
            sys.stderr = flux_fit.TeeStream(original_stderr, log_file)

            try:
                main()
            finally:
                sys.stdout = original_stdout
                sys.stderr = original_stderr
    else:
        main()
