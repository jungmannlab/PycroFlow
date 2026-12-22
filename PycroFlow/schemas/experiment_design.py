"""Pydantic schema for the high-level **Experiment Design**.

The Experiment Design is the human-authored description of an experiment
(volumes, velocities, reservoir names, the per-experiment-type design such as
the SPH-RESI target / RESI rounds).
:class:`PycroFlow.protocols.ProtocolBuilder`
compiles it into the linearized **Run Sequence** (pinned by
:mod:`PycroFlow.schemas.protocol_schema`).

This module models the two experiment types the GUI edits structurally —
``Exchange`` and ``SPH-RESI`` — taken from the fields
:class:`~PycroFlow.protocols.builder.ProtocolBuilder` actually consumes. As in
``protocol_schema``, every model uses ``extra='allow'`` so designs carrying
not-yet-modeled fields still load, and hyphenated keys (``target-rounds``,
``RESI-imager``, ...) are mapped via ``Field(alias=...)`` with
``populate_by_name=True``.

The schema is the single source of truth both for builder/GUI validation and
for the schema-driven structured editor (which renders from ``model_fields``).
"""

from __future__ import annotations

import sys
from typing import Dict, List, Literal, Optional, Union

if sys.version_info >= (3, 9):
    from typing import Annotated
else:  # pragma: no cover - project requires 3.10+
    from typing_extensions import Annotated

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    model_validator,
)

# populate_by_name: accept both python name and JSON alias.
# extra='allow': keep fields we have not modeled yet (forward-compat).
_CFG = ConfigDict(populate_by_name=True, extra="allow")


def _field(default=..., *, alias=None, default_factory=None, **extra):
    """A ``Field`` carrying editor metadata in ``json_schema_extra``.

    All metadata is advisory (it does not affect validation); the
    schema-driven GUI editor reads it to render richer inputs. Recognised
    keys: ``unit`` (label), ``choices`` (static dropdown options),
    ``choices_from`` (dropdown options from an editor *context* key),
    ``allow_none`` (add a blank → None option), ``allow_custom`` (the
    dropdown is editable, so a value outside the option set — or any value
    when the set is unknown — can be typed), ``tooltip``, and for mappings
    ``columns`` / ``display_value_first`` / ``key_choices_from`` /
    ``value_choices_from``. ``default=...`` (the pydantic sentinel) marks a
    required field.

    Units used here: ``µl`` (volumes), ``µl/min`` (velocities), ``s``
    (delays), ``min`` (incubations), ``ms`` (exposure), ``mW`` (laser power).
    """
    extra = {k: v for k, v in extra.items() if v is not None}
    kw = {"alias": alias, "json_schema_extra": (extra or None)}
    if default_factory is not None:
        return Field(default_factory=default_factory, **kw)
    return Field(default, **kw)


def _unit(default=..., unit=None, *, alias=None, tooltip=None):
    """Shorthand for a numeric field with a physical ``unit`` (+ tooltip)."""
    return _field(default, alias=alias, unit=unit, tooltip=tooltip)


def field_meta(field_info) -> dict:
    """Return a model field's editor metadata dict (empty if none).

    Parameters
    ----------
    field_info : pydantic.fields.FieldInfo
        An entry of ``model.model_fields``.
    """
    extra = getattr(field_info, "json_schema_extra", None)
    return dict(extra) if isinstance(extra, dict) else {}


def field_unit(field_info) -> Optional[str]:
    """Return a model field's declared unit, or ``None``."""
    return field_meta(field_info).get("unit")


class ExperimentDesignValidationError(ValueError):
    """Raised when an experiment design fails schema validation.

    Wraps pydantic's ``ValidationError`` so callers catch a single
    PycroFlow-specific class, mirroring
    :class:`PycroFlow.schemas.protocol_schema.SchemaValidationError`.
    """


# --- SPH-RESI nested blocks ----------------------------------------------


class ResiRound(BaseModel):
    """One RESI round: which adapter, and how long to incubate it."""

    model_config = _CFG
    adapter: str = _field(
        choices_from="reservoir_names",
        allow_none=True,
        tooltip="Adapter/docking-strand reservoir injected for this RESI "
        "round.",
    )
    adapter_incubation: float = _unit(
        unit="min",
        tooltip="Minutes to incubate the adapter before imaging this round.",
    )


class TargetRound(BaseModel):
    """Per-target parameters for an SPH-RESI run."""

    model_config = _CFG
    bc_imager_pre: str = _field(
        alias="BC_imager_pre", choices_from="reservoir_names", allow_none=True
    )
    frames_bc_pre: int = Field(alias="frames_BC_pre")
    bc_imager_post: str = _field(
        alias="BC_imager_post", choices_from="reservoir_names", allow_none=True
    )
    frames_bc_post: int = Field(alias="frames_BC_post")
    resi_imager: str = _field(
        alias="RESI-imager", choices_from="reservoir_names", allow_none=True
    )
    resi_frames: int = Field(alias="RESI-frames")
    resi_rounds: List[ResiRound] = Field(alias="RESI-rounds")


class Round0(BaseModel):
    """Optional pre-target imaging round (e.g. alignment structures)."""

    model_config = _CFG
    round0_imager: str = _field(
        choices_from="reservoir_names", allow_none=True
    )
    frames_round0: int


# --- experiment-type design blocks (discriminated on ``type``) -----------


class ExchangeExperiment(BaseModel):
    """Exchange-PAINT experiment design."""

    model_config = _CFG
    type: Literal["Exchange"]
    wash_buffer: str = _field(
        choices_from="reservoir_names",
        allow_none=True,
        tooltip="Reservoir used to wash the sample between imager rounds.",
    )
    initial_imager: Optional[str] = _field(
        None,
        choices_from="reservoir_names",
        allow_none=True,
        tooltip="Imager already present in the sample at the start, so its "
        "injection is skipped for the first round. Leave empty if none.",
    )
    # One dropdown row per exchange round (add/remove), chosen from the
    # design's reservoir names; shown as a 'rounds' box with per-row labels.
    imagers: List[str] = _field(
        default_factory=list,
        choices_from="reservoir_names",
        allow_none=True,
        title="rounds",
        row_label="imager round {}",
        # "Autofill: one per reservoir" uses the non-special subset, so
        # buffers/air/water (assigned a special role) don't become rounds.
        autofill_from="reservoir_names_nonspecial",
        tooltip="The imager reservoirs to cycle through — one wash + inject + "
        "acquisition round each, in this order.",
    )
    monitor_fluid: bool = _field(
        False,
        tooltip="Acquire a short movie CONCURRENTLY with each imager/wash "
        "injection, to watch washing/flushing efficiency live. These "
        "monitoring movies are flagged separately and do not count as "
        "exchange rounds.",
    )
    monitor_t_exp: Optional[float] = _unit(
        None,
        unit="ms",
        tooltip="Exposure time for the wash-monitoring movies. Defaults to "
        "the imaging exposure when left empty.",
    )
    monitor_margin_s: float = _unit(
        2.0,
        unit="s",
        tooltip="Extra seconds of monitoring beyond the estimated fluid-step "
        "duration, so the movie safely covers the whole injection.",
    )
    air_chase_imager: bool = _field(
        False,
        tooltip="Reagent-saver: after injecting each imager, chase the tubing "
        "with a plug of air (from the setup's 'air' reservoir) so the imager "
        "left in the line is pushed into the sample instead of wasted. The air "
        "volume matches the tubing dead-volume from the pump to the sample "
        "needle, so no air reaches the chamber. Requires an 'air' reservoir "
        "wired in the microscope setup; otherwise the chase is skipped.",
    )
    air_chase_buffer: bool = _field(
        False,
        tooltip="Air-chase after each wash-buffer injection too (see "
        "'air chase imager'). Saves wash buffer the same way.",
    )
    final_topup: bool = _field(
        False,
        tooltip="After the run finishes, inject buffer into the sample so it "
        "doesn't dry out before you get back to it.",
    )
    final_wash: bool = _field(
        False,
        tooltip="Wash the sample with the wash buffer once more before the "
        "final top-up (only used when 'final topup' is on).",
    )
    final_topup_reservoir: Optional[str] = _field(
        None,
        choices_from="reservoir_names",
        allow_none=True,
        tooltip="Reservoir to top up the sample from (defaults to the wash "
        "buffer when left empty).",
    )
    final_topup_volume: Optional[float] = _unit(
        None,
        unit="µl",
        tooltip="Volume of buffer to inject at the end (defaults to the wash "
        "volume when left empty). Injected without extraction so it stays in "
        "the chamber.",
    )

    def design_warnings(self):
        """Soft, non-blocking design warnings for this Exchange experiment.

        Reusing an imager is *allowed* — redundant imaging rounds are a
        legitimate thing to want (e.g. for testing), so it is reported as a
        warning rather than raised as a hard error. Note that repeating an
        imager within ``imagers`` (``[R4, R2, R4, R2]``) is ordinary
        Exchange-PAINT and is deliberately NOT warned about; only the
        ``initial_imager`` — which is already in the sample and whose injection
        is skipped — is worth flagging if it is ALSO listed in the rounds
        (it would then be imaged twice, once pre-loaded and once re-injected).
        """
        warnings = []
        if self.initial_imager and self.initial_imager in (self.imagers or []):
            warnings.append(
                "Initial imager {!r} is also listed in the exchange rounds. "
                "It is already in the sample (imaged first, injection "
                "skipped), so it will be imaged again as a redundant round. "
                "Allowed — but if unintended, remove it from the rounds.".format(
                    self.initial_imager
                )
            )
        return warnings


class SphResiExperiment(BaseModel):
    """SPH-RESI experiment design."""

    model_config = _CFG
    type: Literal["SPH-RESI"]
    wash_buffer_1: str = _field(
        choices_from="reservoir_names",
        allow_none=True,
        tooltip="Primary wash buffer, flushed between steps.",
    )
    wash_buffer_2: Optional[str] = _field(
        None,
        choices_from="reservoir_names",
        allow_none=True,
        tooltip="Optional secondary wash buffer (e.g. a high-salt buffer). "
        "Leave empty to use only wash buffer 1.",
    )
    blocker: str = _field(
        choices_from="reservoir_names",
        allow_none=True,
        tooltip="Blocking reagent injected before imaging to suppress "
        "non-specific binding.",
    )
    blocker_incubation: float = _unit(
        unit="min",
        tooltip="Minutes to incubate the blocker in the sample before "
        "washing it out.",
    )
    initial_imager_present: bool = _field(
        False,
        tooltip="Whether the first imager is already in the sample at the "
        "start (skips its first injection).",
    )
    round0: Optional[Round0]
    target_rounds: Dict[str, TargetRound] = Field(alias="target-rounds")


ExperimentBlock = Annotated[
    Union[ExchangeExperiment, SphResiExperiment],
    Field(discriminator="type"),
]


# --- fluid / img / illu sections -----------------------------------------


class FluidParameters(BaseModel):
    """Per-run fluid driver parameters (passed through to the Run Sequence)."""

    model_config = _CFG
    start_velocity: float = _unit(
        500,
        "µl/min",
        tooltip="Flow rate the syringe pump ramps up from at the start of "
        "each stroke.",
    )
    max_velocity: float = _unit(
        10000,
        "µl/min",
        tooltip="Peak flow rate for injecting/withdrawing. Also the default "
        "velocity for any step that does not set its own.",
    )
    stop_velocity: float = _unit(
        500,
        "µl/min",
        tooltip="Flow rate the pump ramps down to at the end of each stroke.",
    )
    pumpout_dispense_velocity: float = _unit(
        290000,
        "µl/min",
        tooltip="Rate at which the extraction (waste) pump empties itself to "
        "waste between strokes.",
    )
    clean_velocity: float = _unit(
        10000,
        "µl/min",
        tooltip="Flow rate used during the tubing-cleaning procedure.",
    )
    clean_delay: float = _unit(
        0, "s", tooltip="Seconds to soak between cleaning strokes."
    )
    mode: str = _field(
        "tubing_ignore",
        choices=["tubing_ignore", "tubing_stack"],
        tooltip="How tubing dead-volume is handled. 'tubing_ignore' pumps the "
        "requested volume as-is; 'tubing_stack' accounts for the reservoir→"
        "pump tubing volume so the requested volume actually reaches the "
        "sample.",
    )
    extractionfactor: float = _field(
        1,
        tooltip="Ratio of volume withdrawn by the extraction pump to volume "
        "injected. >1 removes more than is added (nets liquid out of the "
        "sample); 1 keeps the sample volume constant.",
    )
    inject_pickup_extravol: float = _unit(
        0,
        "µl",
        tooltip="Extra volume the extraction (waste) pump withdraws per "
        "inject, on top of the injected volume, to fully clear the sample "
        "line. (Applied to the pump-out despite the 'pickup' name.)",
    )
    inject_in_to_out_delay: float = _unit(
        0,
        "s",
        tooltip="Pause after the valve switches from the reservoir (in) to "
        "the sample (out) side, letting pressure equilibrate before pushing.",
    )
    inject_out_to_in_delay: float = _unit(
        0,
        "s",
        tooltip="Pause after the valve switches from the sample (out) back to "
        "the reservoir (in) side.",
    )
    inject_precreate_underpressure: bool = _field(
        False,
        tooltip="Briefly pull back before injecting to pre-load a slight "
        "under-pressure, reducing dribble when the valve opens.",
    )


class CleaningSettings(BaseModel):
    """Tubing-cleaning configuration for the manual clean procedure.

    Cleaning is **not** part of the Run Sequence — these settings are threaded
    into ``LegacyArchitecture`` (via ``configs.assemble_hamilton_config``) and
    consumed by ``clean_tubings()``. Each cleaning round uses one
    cleaning-liquid reservoir; rounds run in order. Whether the liquid is
    reused across reservoirs (shuttled through them) or discarded (fresh liquid
    per reservoir) is a single global choice.
    """

    model_config = _CFG
    # One dropdown row per cleaning round (add/remove), chosen from the
    # design's reservoir names; shown as a 'cleaning rounds' box with per-row
    # labels — mirrors the Exchange ``imagers`` pattern.
    cleaning_rounds: List[Union[int, str]] = _field(
        default_factory=list,
        choices_from="reservoir_names",
        allow_none=True,
        title="cleaning rounds",
        row_label="clean round {}",
        tooltip="Cleaning-liquid reservoirs, one per round, used in order "
        "(e.g. an H2O round then an IPA round).",
    )
    reuse_cleaning_liquid: bool = _field(
        True,
        tooltip="Reuse the cleaning liquid by shuttling it through every "
        "reservoir in turn (fewer µl), or discard it and draw fresh liquid for "
        "each reservoir (more thorough, more liquid).",
    )
    pre_empty_volume: Optional[float] = _unit(
        None,
        "µl",
        tooltip="Volume to extract from each reservoir before cleaning starts, "
        "clearing leftover protocol liquid. Blank or 0 skips the pre-empty.",
    )
    default_reservoir_load: Optional[float] = _unit(
        None,
        "µl",
        tooltip="Default volume loaded into each reservoir at the start of a "
        "run. The Clean dialog uses it to estimate the leftover "
        "(loaded − injected) to pump out before cleaning; blank means enter "
        "it per reservoir in the dialog.",
    )
    extra_volume: float = _unit(
        100,
        "µl",
        tooltip="Volume pushed through each path beyond its tubing volume, so "
        "the whole path is flushed.",
    )
    clean_velocity: float = _unit(
        10000, "µl/min", tooltip="Flow rate used during cleaning."
    )
    clean_delay: float = _unit(
        0, "s", tooltip="Seconds to soak between cleaning strokes."
    )
    flush_out_strokes: int = _field(
        1,
        tooltip="Number of extraction strokes the output (waste) pump makes "
        "when expelling each cleaned path to waste.",
    )
    require_needles_confirmation: bool = _field(
        True,
        tooltip="Ask the operator to confirm the input and output needles "
        "share a container (fluidly connected) before cleaning starts.",
    )


class FluidSettings(BaseModel):
    """Experiment-level fluid settings + the experiment-type design block.

    The reservoir tables come first (they define the names the rest of the
    design refers to). Wash buffers are not repeated here — they live in the
    ``experiment`` block.
    """

    model_config = _CFG
    reservoir_names: Dict[int, str] = _field(
        # One fixed row per reservoir wired in the setup (in id order); name the
        # ones you use, leave the rest blank — a blank name behaves exactly like
        # a reservoir not listed at all. Replaces the old free-form add/remove
        # table where ids could be out of order or duplicated.
        rows_from="reservoir_ids",
        columns=["Reservoir ID", "Name"],
        # The names defined here populate the imager/buffer dropdowns; publish
        # them live so those dropdowns update as the table is edited.
        provides="reservoir_names",
        tooltip="Name the reservoirs you use (one row per setup reservoir). "
        "Every imager/buffer/adapter field elsewhere in the design picks from "
        "these names; un-named reservoirs are ignored.",
    )
    # Stored name -> id, but displayed (ID, name) for consistency with
    # reservoir_names (display_value_first swaps the columns; the id column
    # offers the setup's reservoir ids).
    special_names: Dict[str, int] = _field(
        default_factory=dict,
        display_value_first=True,
        value_choices_from="reservoir_ids",
        # Publish the special reservoir ids so the imager-round autofill can
        # skip reservoirs assigned a special role (buffers/air/water).
        provides="special_reservoir_ids",
        columns=["Reservoir ID", "Special name"],
        tooltip="Reservoirs the procedures reference by a fixed role name "
        "(e.g. 'flushbuffer_a' for the wash/flush buffer used by fill/clean).",
    )
    vol_wash: float = _unit(
        unit="µl",
        tooltip="Volume of wash buffer flushed through the sample after each "
        "imaging round, to clear the previous imager.",
    )
    vol_reagent: Optional[float] = _unit(
        None,
        "µl",
        tooltip="Volume of imager/reagent dispensed into the sample BEFORE "
        "imaging each round — imager, adapter and blocker alike. Used by both "
        "Exchange and SPH-RESI. (Exchange designs predating this split fall "
        "back to the old 'vol_imager_post' for this.)",
    )
    vol_reagent_post: Optional[float] = _unit(
        None,
        "µl",
        tooltip="Optional PER-ROUND top-up: this volume of imager/reagent is "
        "dispensed into the sample AFTER imaging EACH round, so an N-round run "
        "injects it N times (e.g. 200 µl over 11 rounds = 2.2 ml total). For a "
        "single end-of-run top-up use the experiment block's 'final topup' "
        "instead. Leave empty to skip it.",
    )
    sample_capacity: Optional[float] = _unit(
        None,
        "µl",
        tooltip="Maximum volume the sample chamber/well can hold. When set, "
        "translating the design simulates the per-step sample volume and "
        "refuses to build a protocol that would overflow it. Leave empty to "
        "skip the overflow check.",
    )
    sample_initial_volume: float = _unit(
        0,
        "µl",
        tooltip="Volume already in the sample chamber when the run starts — the "
        "overflow check counts up from here.",
    )
    vol_remove_before_flush: float = _unit(
        0,
        "µl",
        tooltip="Volume withdrawn from the sample just before the wash flush, "
        "so the incoming liquid is not diluted by the old liquid.",
    )
    wait_after_pickup: float = _unit(
        0,
        "s",
        tooltip="Seconds to pause after the syringe draws liquid before it "
        "dispenses, letting the flow settle.",
    )
    cleaning: CleaningSettings = Field(default_factory=CleaningSettings)
    experiment: ExperimentBlock

    @model_validator(mode="before")
    @classmethod
    def _migrate_legacy_cleaning_reservoirs(cls, data):
        """Back-compat: fold a legacy flat ``cleaning_reservoirs`` list into the
        cleaning section's ``cleaning_rounds`` so old designs still load."""
        if isinstance(data, dict) and "cleaning_reservoirs" in data:
            legacy = data.pop("cleaning_reservoirs")
            cleaning = data.get("cleaning")
            if cleaning is None:
                cleaning = {}
            if (
                isinstance(cleaning, dict)
                and "cleaning_rounds" not in cleaning
            ):
                cleaning["cleaning_rounds"] = list(legacy or [])
            data["cleaning"] = cleaning
        return data


class FluidSection(BaseModel):
    model_config = _CFG
    enabled: bool = _field(
        True,
        tooltip="Include this subsystem when translating to the Run "
        "Sequence. Deselect to leave it out of the run.",
    )
    parameters: FluidParameters = Field(default_factory=FluidParameters)
    settings: FluidSettings


class ImgParameters(BaseModel):
    model_config = _CFG
    show_progress: bool = True
    show_display: bool = True
    close_display_after_acquisition: bool = True


class ImgSettings(BaseModel):
    model_config = _CFG
    t_exp: float = _unit(unit="ms", tooltip="Camera exposure time per frame.")
    # frames may be a single count or a per-imager mapping (Exchange).
    frames: Optional[Union[int, Dict[str, int]]] = _field(
        None,
        tooltip="Frames to acquire per imaging round — a single count for "
        "all rounds, or one count per imager name.",
    )
    darkframes: Optional[int] = _field(
        None,
        tooltip=(
            "Frames to acquire after each wash, to check the sample "
            "went dark. Leave empty to skip dark-frame acquisitions "
            "entirely — the wash itself still runs."
        ),
    )
    use_positions: bool = _field(
        False,
        tooltip=(
            "Acquire every position saved in Micro-Manager's position list "
            "at each imaging step: the stage visits each position (PFS "
            "re-engaged) and records one movie per position. Save the "
            "position list in MM before starting the run; all positions are "
            "imaged before the round signals the fluid exchange."
        ),
    )
    folder_structure: Literal["flat", "by_round", "by_position"] = _field(
        "flat",
        choices=["flat", "by_round", "by_position"],
        tooltip=(
            "How per-round / per-position movies are laid out under the run "
            "folder. 'flat': one dataset folder each, position as a '_posN' "
            "suffix. 'by_round': one folder per round, positions nested "
            "inside (round/posN). 'by_position': one folder per position, "
            "rounds nested inside (posN/round). With a single position no "
            "position sub-folder or suffix is added. Dark-round and "
            "wash-monitor movies and all PFS logs always go under "
            "'supporting_data/'."
        ),
    )
    filename_template: str = _field(
        "round{round}_{name}",
        tooltip=(
            "Dataset-folder name template for round movies. Placeholders: "
            "{round} (round index), {name} (imager/target), {role} "
            "(acquisition/dark/monitor), {pos} (position index). Default "
            "'round{round}_{name}'. When 'flat' and {pos} is not in the "
            "template, a '_posN' suffix is appended for multi-position runs."
        ),
    )


class ImgSection(BaseModel):
    model_config = _CFG
    enabled: bool = _field(
        True,
        tooltip="Include this subsystem when translating to the Run "
        "Sequence. Deselect to leave it out of the run.",
    )
    parameters: ImgParameters = Field(default_factory=ImgParameters)
    settings: ImgSettings


class IlluSettings(BaseModel):
    model_config = _CFG
    laser: int = _field(
        choices_from="lasers",
        allow_custom=True,
        tooltip=(
            "Laser line (nm). The dropdown lists the lines the setup's "
            "monet config declares; any other value can be typed in."
        ),
    )
    power_acq: float = _unit(
        unit="mW", tooltip="Laser power at the sample while acquiring frames."
    )
    power_nonacq: Optional[float] = _unit(
        None,
        "mW",
        tooltip="Laser power between acquisitions (fluid exchange / waiting). "
        "Defaults to the acquisition power when left empty.",
    )
    warmup_delay: float = _unit(
        0,
        "s",
        tooltip="Seconds to hold at power before acquiring, letting the laser "
        "output stabilise.",
    )
    shutter_off_nonacq: bool = _field(
        False,
        tooltip="Close the shutter between acquisitions to spare the sample "
        "from light exposure while not imaging.",
    )
    lasers_off_finally: bool = _field(
        False, tooltip="Switch the lasers off when the whole run finishes."
    )

    @model_validator(mode="after")
    def _default_nonacq_power(self):
        # The builder emits a non-acquisition 'set power' step; default it to
        # the acquisition power when not given so it is never None.
        if self.power_nonacq is None:
            self.power_nonacq = self.power_acq
        return self


class IlluSection(BaseModel):
    # No 'parameters': the monet config name comes from the chosen microscope
    # setup (not the design), and the old channel_group/filter/ROI were unused.
    model_config = _CFG
    enabled: bool = _field(
        True,
        tooltip="Include this subsystem when translating to the Run "
        "Sequence. Deselect to leave it out of the run.",
    )
    settings: IlluSettings


class ExperimentDesign(BaseModel):
    """Top-level experiment design (compiles to a Run Sequence)."""

    model_config = _CFG
    base_name: str
    save_dir: str = "."
    fluid: FluidSection
    img: ImgSection
    illu: Optional[IlluSection] = None


def validate_experiment_design(data) -> ExperimentDesign:
    """Validate an experiment-design dict, returning the parsed model.

    Parameters
    ----------
    data : dict
        The experiment design (e.g. parsed from YAML).

    Returns
    -------
    ExperimentDesign
        The validated model. Use ``model_dump(by_alias=True)`` to get a dict
        with the on-disk (hyphenated) keys back.

    Raises
    ------
    ExperimentDesignValidationError
        If validation fails.
    """
    try:
        return ExperimentDesign.model_validate(data)
    except ValidationError as exc:
        raise ExperimentDesignValidationError(
            "Experiment design validation failed:\n{}".format(exc)
        ) from exc


def design_warnings(design) -> List[str]:
    """Collect soft, non-blocking warnings for an experiment design.

    These are advisory notes (e.g. an imager reused in a way that produces a
    redundant imaging round) that should be surfaced to the operator WITHOUT
    blocking save/translate. Hard problems still raise during validation; this
    is strictly for the "allowed but worth a heads-up" cases.

    Parameters
    ----------
    design : ExperimentDesign or dict
        A validated model, or a design dict (validated here; an invalid dict
        yields no warnings — the hard validation error surfaces elsewhere).

    Returns
    -------
    list of str
        Human-readable warning messages (empty when nothing to flag).
    """
    if not isinstance(design, ExperimentDesign):
        try:
            design = validate_experiment_design(design)
        except ExperimentDesignValidationError:
            return []
    experiment = getattr(
        getattr(getattr(design, "fluid", None), "settings", None),
        "experiment",
        None,
    )
    getter = getattr(experiment, "design_warnings", None)
    return list(getter()) if callable(getter) else []
