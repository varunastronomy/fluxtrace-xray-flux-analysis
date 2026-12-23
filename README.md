<!-- PORTFOLIO_VISUAL_START -->
<p align="center">
  <img src="assets/portfolio-header.gif" width="960" alt="FluxTrace · Measure model-dependent X-ray fluxes and uncertainties across observations.">
</p>
<!-- PORTFOLIO_VISUAL_END -->

# FluxTrace

[Synthetic FluxTrace cover](assets/fluxtrace-banner.png)

### X-ray spectral model flux measurement and reporting

[![Quality checks](https://github.com/varunastronomy/fluxtrace-xray-flux-analysis/actions/workflows/quality-checks.yml/badge.svg)](https://github.com/varunastronomy/fluxtrace-xray-flux-analysis/actions/workflows/quality-checks.yml)
[![Python](https://img.shields.io/badge/Python-3.10%2B-177E78?logo=python&logoColor=white)](https://www.python.org/)
[![XSPEC](https://img.shields.io/badge/Backend-PyXspec-177E78)](https://heasarc.gsfc.nasa.gov/xanadu/xspec/python/html/)

FluxTrace is a standalone PyXspec workflow for measuring absorbed, unabsorbed, bolometric, total-model, or selected-component fluxes from saved spectral fits. It applies `cflux`, propagates XSPEC confidence limits in logarithmic flux, writes per-observation reports, and normalizes heterogeneous report values into consolidated CSV tables.

> **Independent-software notice:** FluxTrace is custom research software by M. Varun and is not affiliated with or endorsed by NASA, HEASARC, XSPEC, HEASoft, or any mission team.
>
> **Scientific boundary:** model flux is conditional on the fitted model, parameter constraints, absorption treatment, integration band, calibration, and extrapolation. A bolometric or component flux is not a direct model-independent measurement.

## Copyright, permission, and mandatory citation

> **COPYRIGHT © 2026 M. VARUN, CHRIST (DEEMED TO BE UNIVERSITY), BENGALURU (BANGALORE), INDIA. ALL RIGHTS RESERVED.**
>
> **NO PERMISSION IS GRANTED TO USE, COPY, MODIFY, REDISTRIBUTE, REPUBLISH, OR INCORPORATE THIS SOFTWARE INTO ANOTHER PROJECT WITHOUT PRIOR WRITTEN PERMISSION FROM THE AUTHOR. WHEN PERMISSION IS GRANTED, CLEAR ATTRIBUTION AND CITATION OF M. VARUN AND THIS REPOSITORY ARE MANDATORY.**

## Workflow

```mermaid
flowchart LR
    A[Saved spectral-fit XCM] --> B[Restore model and parameter states]
    B --> C[Select absorbed, unabsorbed, or bolometric flux]
    C --> D[Wrap total model or component with cflux]
    D --> E[Fit and calculate log-flux interval]
    E --> F[Convert to linear flux and asymmetric errors]
    F --> G[Per-ObsID report and saved XCM]
    G --> H[Exponent-normalized final CSV]
```

<p align="center"><img src="assets/fluxtrace-workflow.gif" alt="Synthetic FluxTrace workflow animation" width="900"></p>

All cover and animation values are synthetic and illustrative.

## Capabilities

- Processes observation lists in general or targeted-refit mode.
- Locates saved spectral-fit XCM files consistently across ObsIDs.
- Supports absorbed, unabsorbed, and bolometric flux configurations.
- Constructs editable `cflux` model expressions for total or component fluxes.
- Applies global parameter-freeze specifications reproducibly.
- Calculates confidence intervals for `lg10Flux` and converts them to linear asymmetric flux uncertainties.
- Preserves fitted model/parameter states while adding the flux convolution.
- Saves flux-specific XCM files and human-readable reports.
- Collects total and component reports into final parameter-by-ObsID CSV files.
- Detects mixed `×10^-10` and `×10^-11` report scales, chooses a consistent exponent, and rescales values before merging.
- Supports review and refitting of failed or invalid flux-error results.

## Run

Requires HEASoft/XSPEC with PyXspec available:

```bash
python fluxtrace.py obs_list.txt
```

The program prompts for the run mode, flux definition, energy band, saved model, parameter freezing, and review choices. Optional terminal logging defaults to no and requires explicit `y` or `yes`.

## Flux interpretation

If XSPEC returns `lg10Flux = L` with lower and upper bounds, FluxTrace converts these through `F = 10^L` and reports asymmetric linear-space errors. The result remains conditional on the selected model and energy range.

- Absorbed flux includes attenuation in the model expression.
- Unabsorbed flux requires placing `cflux` so absorption is excluded from the integrated intrinsic component.
- Bolometric flux often extrapolates beyond the fitted detector band and is therefore more model-dependent.
- Component fluxes in additive models can be covariant and should not automatically be interpreted as independent physical luminosities.

## Outputs

Outputs include flux-specific saved XCM files, per-observation flux reports, report lists, success/failure logs when enabled, and consolidated flux CSV tables with consistent scientific-notation scaling.

## Validation boundary

The public copy passed static Python parsing and repository checks. GitHub Actions cannot execute PyXspec fits because XSPEC is an external HEASoft component. No spectrum was refitted and no scientific flux was reproduced for publication. Synthetic visuals are not validation.

## Citation and author

See [`CITATION.cff`](CITATION.cff). Citation does not replace written permission.

**M. Varun**<br>X-ray astronomy researcher and scientific Python developer<br>CHRIST (Deemed to be University), Bengaluru, India<br>[GitHub: varunastronomy](https://github.com/varunastronomy)
