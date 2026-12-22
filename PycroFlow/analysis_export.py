"""Generate a picasso-workflow ``analysis/`` folder for an acquired run.

After an Exchange-PAINT run, PycroFlow can drop an ``analysis/`` folder next to
the raw data containing the two files the **picasso-workflow GUI** loads when you
point it at a results folder:

* ``start_workflow.py`` — the Python workflow definition (the GUI parses it for
  the ``datasets`` dict + the ``workflow_modules_sgl`` / ``workflow_modules_agg``
  module lists, and it is directly runnable);
* ``src_loc.yaml`` — the input dataset list (``#tags`` + ``filepath``), in the
  ``picasso.io`` info format the GUI reads.

The generated workflow is a sensible **starting point** the operator reviews,
edits, and runs — it is not meant to be final. Modules used (the user's choice):

* single dataset: ``analysis_documentation`` → ``load_dataset_movie`` →
  ``picasso_localize`` → ``picasso_undrift_rcc`` → ``picasso_undrift_aim`` →
  ``save_single_dataset``
* aggregation: ``analysis_documentation`` → ``load_datasets_to_aggregate`` →
  ``align_channels`` → ``save_datasets_aggregated``

This module only writes text — it does **not** import picasso-workflow (that is a
separate project). It mirrors the file format of the templates the
picasso-workflow GUI itself emits.
"""

from __future__ import annotations

import os
import pprint
import re
from datetime import datetime

import yaml
from loguru import logger

#: Default dataset name when the design doesn't supply one (user's convention).
DEFAULT_DATASET_NAME = "cell 1"
#: Sub-folder written next to the raw data.
ANALYSIS_DIRNAME = "analysis"
#: Run-folder entries that are not acquisition datasets (mirrors
#: ``imaging.SUPPORTING_DIRNAME``; duplicated to keep this module free of the
#: pycromanager-importing ``imaging`` module).
_NON_DATASET_ENTRIES = frozenset({"supporting_data", ANALYSIS_DIRNAME})
#: Top-level files treated as a movie dataset.
_MOVIE_SUFFIXES = (".ome.tif", ".tif", ".tiff", ".nd2")
#: Matches the ``_pos<N>`` tag the imaging system adds to a dataset folder name
#: in the (default) ``flat`` multi-position layout, e.g.
#: ``round1_LifeAct_pos2_1``. Used to split a multi-position run into one
#: analysis group per position.
_POS_RE = re.compile(r"_pos(\d+)")


def _channel_tag(dataset_name, channel):
    """Build a picasso-workflow ``"<dataset>_<channel>"`` tag.

    picasso-workflow groups a flat tag list into datasets by splitting each tag
    on its **last** underscore (``name.rsplit("_", 1)`` — see its GUI
    ``_simple_to_tree`` / ``manual_to_workflow``): everything before is the
    dataset, the final group is the channel. So every channel of one dataset
    must share a dataset prefix and the channel part must carry **no**
    underscore, else each round would be read as its own one-channel dataset.
    The channel's underscores are therefore replaced with ``-`` so the only
    underscore in the tag is the dataset/channel separator.
    """
    return "{}_{}".format(dataset_name, channel.replace("_", "-"))


def single_dataset_modules():
    """The single-dataset workflow module list (``(name, params)`` tuples)."""
    return [
        ("analysis_documentation", {}),
        (
            "load_dataset_movie",
            {
                "filename": ("$$map", "filepath"),
                "sample_movie": {
                    "filename": "selected_frames.mp4",
                    "n_sample": 40,
                    "max_quantile": 0.9998,
                    "fps": 2.0,
                },
                "load_camera_info": False,
            },
        ),
        (
            "picasso_localize",
            {"fit_method": "mle", "gradient": 5000},
        ),
        ("picasso_undrift_rcc", {}),
        ("picasso_undrift_aim", {}),
        (
            "save_single_dataset",
            # One "<tag>.hdf5" per channel in an aggregation run.
            {"filename": ("$$map", "#tags", None)},
        ),
    ]


def aggregation_modules(sgl_modules=None):
    """The aggregation workflow module list.

    The ``load_datasets_to_aggregate`` step references the single-dataset
    ``save_single_dataset`` result by its **zero-padded index** in the sgl list
    (``NN_save_single_dataset``), so it is computed from ``sgl_modules`` to stay
    correct if the single workflow is edited.
    """
    sgl = sgl_modules or single_dataset_modules()
    try:
        save_idx = next(
            i for i, (n, _) in enumerate(sgl) if n == "save_single_dataset"
        )
    except StopIteration:  # pragma: no cover - sgl always has it
        save_idx = len(sgl) - 1
    save_ref = "all_results, single_dataset, $$all, {:02d}_save_single_dataset, filepath".format(  # noqa: E501
        save_idx
    )
    return [
        ("analysis_documentation", {}),
        (
            "load_datasets_to_aggregate",
            {
                "filepaths": ("$$get_prior_result", save_ref),
                "tags": ("$$map", "#tags"),
            },
        ),
        (
            "align_channels",
            {
                "align_pars": {
                    "max_iterations": 5,
                    "convergence": 0.001,
                    "force_method": "RCC",
                    "max_shift": 50.0,
                    "plot_histogram": False,
                },
                "fig_filename": "fig_align.png",
                "crop_boundaries": True,
            },
        ),
        ("save_datasets_aggregated", {}),
    ]


def src_loc_info(tags, filepaths):
    """The ``src_loc.yaml`` content: the datasets dict.

    This must be a **bare mapping** (``{'#tags': [...], 'filepath': [...]}``),
    NOT a list — that's what ``picasso.io.save_info(path, [datasets])`` writes
    (each info dict as its own YAML document, so a single ``[datasets]`` is one
    bare-dict document). The picasso-workflow GUI's folder loader requires
    ``isinstance(yaml.safe_load(f), dict)`` and silently ignores a list, so a
    list left the dataset table empty ("the files don't load").
    """
    return {"#tags": list(tags), "filepath": list(filepaths)}


def _render_assignment(name, obj):
    """``name = <pretty python literal>`` (valid, readable Python)."""
    body = pprint.pformat(obj, width=76, sort_dicts=False)
    return "{} = {}".format(name, body)


def render_start_workflow(tags, filepaths, aggregate=True):
    """Return the text of a ``start_workflow.py`` for these datasets.

    Parameters
    ----------
    tags : list of str
        Channel / dataset identifiers (one per imager round).
    filepaths : list of str
        Imaging-data paths, one per tag (same order).
    aggregate : bool, default True
        Emit an aggregation workflow (single-dataset per channel + an
        across-channel aggregation). ``False`` emits a single-dataset-only
        workflow (``SingleWorkflowCoordinator``).

    Returns
    -------
    str
        Valid, runnable Python matching the picasso-workflow GUI's format.
    """
    datasets = {"#tags": list(tags), "filepath": list(filepaths)}
    sgl = single_dataset_modules()
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    wf_type = (
        "Aggregation Workflow" if aggregate else "Single-dataset Workflow"
    )
    coord = (
        "AggregationWorkflowCoordinator"
        if aggregate
        else "SingleWorkflowCoordinator"
    )

    lines = [
        "#!/usr/bin/env python",
        '"""',
        "Script Name: start_workflow.py",
        "Generated by: PycroFlow",
        "Generated on: {}".format(stamp),
        "Workflow type: {}".format(wf_type),
        "",
        "A starting point for picasso-workflow analysis of a PycroFlow run.",
        "Review / edit the modules + parameters, then run this file or load",
        "this folder in the picasso-workflow GUI.",
        '"""',
        "",
        "import os",
        "from picasso import io",
        "from picasso_workflow.metaworkflow import {}".format(coord),
        "",
        "# Confluence configuration (optional; set via environment variables).",
        'confluence_url = os.getenv("CONFLUENCE_URL")',
        'confluence_token = os.getenv("CONFLUENCE_TOKEN")',
        'confluence_space = os.getenv("CONFLUENCE_SPACE")',
        'base_page = os.getenv("CONFLUENCE_BASE_PAGE")',
        "",
        "# Dataset configuration (imager rounds -> acquired movies).",
        _render_assignment("datasets", datasets),
        "",
        _render_assignment("workflow_modules_sgl", sgl),
    ]
    if aggregate:
        lines += [
            "",
            _render_assignment(
                "workflow_modules_agg", aggregation_modules(sgl)
            ),
        ]
    lines += [
        "",
        "",
        'if __name__ == "__main__":',
        "    working_folder = os.path.dirname(os.path.abspath(__file__))",
        '    src_loc_file = os.path.join(working_folder, "src_loc.yaml")',
        "    io.save_info(src_loc_file, [datasets])",
        "    analysis_name = os.path.split(working_folder)[-1]",
        "",
        "    coordinator = {}(".format(coord),
        "        src_loc_file,",
        "        analysis_name,",
        "        working_folder,",
        "        confluence_url,",
        "        confluence_space,",
        "        confluence_token,",
        "        base_page,",
        "        always_save=True,",
        "    )",
    ]
    if aggregate:
        lines.append(
            "    coordinator.run_analysis("
            "workflow_modules_sgl, workflow_modules_agg)"
        )
    else:
        lines.append("    coordinator.run_analysis(workflow_modules_sgl)")
    lines.append("")
    return "\n".join(lines)


def _dataset_movie_path(folder):
    """The first image file inside a pycromanager dataset ``folder``, or None.

    picasso's ``load_dataset_movie`` wants the first image file of a dataset,
    not the folder — for a pycromanager NDTiff dataset that is
    ``<prefix>_NDTiffStack.tif`` (the chunk with no ``_<n>`` index), e.g.
    ``round1_LifeAct_1/round1_LifeAct_NDTiffStack.tif``. Falls back to the first
    ``.ome.tif`` / ``.tif`` / ``.nd2`` in the folder.
    """
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return None
    nd = [n for n in names if n.endswith("NDTiffStack.tif")]
    if nd:
        return os.path.join(folder, nd[0])
    movies = [n for n in names if n.lower().endswith(_MOVIE_SUFFIXES)]
    if movies:
        return os.path.join(folder, movies[0])
    return None


def analysis_targets_from_run(run_dir, dataset_name=DEFAULT_DATASET_NAME):
    """Derive ``(tags, filepaths)`` by scanning a PycroFlow run folder.

    Each top-level acquisition dataset becomes one channel: a pycromanager
    dataset folder, or a top-level movie file (``.ome.tif`` / ``.tif`` /
    ``.nd2``). ``supporting_data/`` (dark / monitor movies + PFS logs) and the
    ``analysis/`` folder are skipped, and entries are sorted by name for a
    stable channel order. The channel tag is ``<dataset_name>_<entry>`` so the
    imager-round folder names (``round{round}_{name}`` from the design) carry
    through as readable channel names.

    Parameters
    ----------
    run_dir : str
        The run's output folder (``imaging.config['save_dir']`` after a run).
    dataset_name : str, default ``'cell 1'``
        Prefix for every channel tag.

    Returns
    -------
    (list of str, list of str)
        ``(tags, filepaths)`` — possibly empty if nothing was acquired.
    """
    entries = _scan_dataset_entries(run_dir)
    tags = [_channel_tag(dataset_name, n) for n, _ in entries]
    filepaths = [p for _, p in entries]
    return tags, filepaths


def _scan_dataset_entries(run_dir):
    """Scan a run folder's top-level acquisition datasets.

    Returns ``[(entry_name, filepath), ...]`` sorted by name, skipping
    ``supporting_data`` / ``analysis`` and dotfiles. A pycromanager dataset
    folder resolves to its first image file; a top-level movie keeps its path
    with the extension stripped from the name.
    """
    entries = []
    for name in sorted(os.listdir(run_dir)):
        if name in _NON_DATASET_ENTRIES or name.startswith("."):
            continue
        path = os.path.join(run_dir, name)
        if os.path.isdir(path):
            # A pycromanager dataset is a folder; picasso loads the FIRST image
            # file inside it (e.g. ``<prefix>_NDTiffStack.tif``), not the folder.
            entries.append((name, _dataset_movie_path(path) or path))
        elif name.lower().endswith(_MOVIE_SUFFIXES):
            entries.append((_strip_movie_ext(name), path))
    return entries


def _strip_movie_ext(name):
    """Drop a single/double movie extension (``.ome.tif`` / ``.tif`` / …)."""
    for suf in _MOVIE_SUFFIXES:
        if name.lower().endswith(suf):
            return name[: -len(suf)]
    return name


def _has_subdir(path):
    """True if ``path`` contains at least one child directory."""
    try:
        return any(
            os.path.isdir(os.path.join(path, c)) for c in os.listdir(path)
        )
    except OSError:
        return False


def _dataset_leaves(run_dir, _depth=2):
    """Yield ``(relpath, filepath)`` for every acquisition dataset under a run.

    A dataset is a pycromanager dataset folder (resolved to its first image
    file) or a top-level movie file. The nested multi-position layouts
    (``<round>/pos<N>/`` and ``pos<N>/<round>/`` from
    :func:`PycroFlow.imaging.plan_acquisition_targets`) nest datasets one level
    down, so a plain container folder (no image of its own but holding
    sub-folders) is recursed into — up to ``_depth`` levels — and its leaves
    carry the full relative path. ``supporting_data`` / ``analysis`` and
    dotfiles are skipped at every level.
    """
    leaves = []
    try:
        names = sorted(os.listdir(run_dir))
    except OSError:
        return leaves
    for name in names:
        if name in _NON_DATASET_ENTRIES or name.startswith("."):
            continue
        path = os.path.join(run_dir, name)
        if os.path.isdir(path):
            movie = _dataset_movie_path(path)
            if movie is not None:
                leaves.append((name, movie))
            elif _depth > 0 and _has_subdir(path):
                for rel, fpath in _dataset_leaves(path, _depth - 1):
                    leaves.append((os.path.join(name, rel), fpath))
            else:
                # No image and no sub-folders: keep the folder as a fallback
                # path (matches the flat-scan behaviour for an empty dataset).
                leaves.append((name, path))
        elif name.lower().endswith(_MOVIE_SUFFIXES):
            leaves.append((_strip_movie_ext(name), path))
    return leaves


def _split_position(relpath):
    """Split a dataset relpath into ``(position, channel_key)``.

    Handles the position tag wherever the imaging layout puts it: embedded in a
    flat dataset-folder name (``round1_LifeAct_pos2_1``) or as a whole path
    component of a nested layout (``pos2/round1_LifeAct`` or
    ``round1_LifeAct/pos2``). ``position`` is ``None`` when no ``pos<N>`` tag is
    present. ``channel_key`` is the remaining round identifier with the tag
    removed, so the same round at different positions yields the same channel.
    """
    pos = None
    channel_parts = []
    for part in relpath.replace("\\", "/").split("/"):
        whole = re.fullmatch(r"pos(\d+)", part)
        if whole:
            pos = int(whole.group(1))
            continue
        embedded = _POS_RE.search(part)
        if embedded:
            pos = int(embedded.group(1))
            part = _POS_RE.sub("", part, count=1)
        channel_parts.append(part)
    return pos, "_".join(channel_parts)


def analysis_groups_from_run(run_dir, dataset_name=DEFAULT_DATASET_NAME):
    """Group a run folder's datasets into picasso-workflow aggregation groups.

    A picasso-workflow aggregation group is **one field of view** (one cell /
    position); its ``#tags`` are the imager-round channels aligned together.

    * A run **without** multiple positions is a single group — every round
      folder is a channel of one dataset (e.g. a 4-round Exchange run → one
      ``cell 1`` with four channels).
    * A run **with** positions splits into **one group per position**, each
      with the rounds as channels — aligning channels across different
      positions is meaningless. Positions are detected in any of the layouts
      :func:`PycroFlow.imaging.plan_acquisition_targets` emits (flat
      ``..._pos<N>`` names, or nested ``pos<N>/<round>`` / ``<round>/pos<N>``).
      Datasets with no position tag in an otherwise multi-position run are kept
      as their own ``'unpositioned'`` group (and logged) rather than dropped.

    Parameters
    ----------
    run_dir : str
        The run's output folder.
    dataset_name : str, default ``'cell 1'``
        Prefix for every channel tag.

    Returns
    -------
    list of (str or None, list of str, list of str)
        ``(label, tags, filepaths)`` per group. ``label`` is ``None`` for the
        single no-position group, ``'pos<N>'`` per position, or
        ``'unpositioned'`` for tag-less datasets alongside positions. Possibly
        empty when nothing was acquired.
    """
    by_pos = {}
    for relpath, filepath in _dataset_leaves(run_dir):
        pos, channel = _split_position(relpath)
        by_pos.setdefault(pos, []).append((channel, filepath))

    positions = sorted(p for p in by_pos if p is not None)
    if not positions:
        items = by_pos.get(None, [])
        tags = [_channel_tag(dataset_name, ch) for ch, _ in items]
        return [(None, tags, [fp for _, fp in items])]

    def _group(label, items):
        tags = [_channel_tag(dataset_name, ch) for ch, _ in items]
        return (label, tags, [fp for _, fp in items])

    groups = [_group("pos{}".format(pos), by_pos[pos]) for pos in positions]
    # Never silently drop datasets that carry no position tag in a
    # multi-position run — export them together, loudly.
    if None in by_pos:
        logger.warning(
            "analysis export: {} dataset(s) without a position tag in a "
            "multi-position run — exported under 'unpositioned'.".format(
                len(by_pos[None])
            )
        )
        groups.append(_group("unpositioned", by_pos[None]))
    return groups


def export_from_run(
    run_dir,
    dataset_name=DEFAULT_DATASET_NAME,
    aggregate=True,
    overwrite=False,
):
    """Scan ``run_dir`` and write ``run_dir/analysis/`` for picasso-workflow.

    Groups the run with :func:`analysis_groups_from_run`, then writes one
    picasso-workflow folder per group via :func:`write_analysis_folder`:

    * no positions → a single ``run_dir/analysis/`` (one cell, the rounds as
      channels);
    * multiple positions → ``run_dir/analysis/pos<N>/`` per position, each a
      self-contained one-cell / multi-channel folder (a single multi-position
      ``src_loc.yaml`` can't be written — picasso-workflow's folder loader reads
      it with ``yaml.safe_load``, which rejects a multi-document file).

    Returns the ``analysis/`` path (its parent for the multi-position case), or
    ``None`` when the run folder held no acquisition datasets (logged, not
    raised).
    """
    groups = [
        (label, tags, paths)
        for label, tags, paths in analysis_groups_from_run(
            run_dir, dataset_name
        )
        if tags
    ]
    if not groups:
        logger.warning(
            "analysis export: no acquisition datasets found in {} — "
            "nothing written.".format(run_dir)
        )
        return None
    out_dir = os.path.join(run_dir, ANALYSIS_DIRNAME)
    if len(groups) == 1 and groups[0][0] is None:
        _, tags, filepaths = groups[0]
        return write_analysis_folder(
            out_dir, tags, filepaths, aggregate=aggregate, overwrite=overwrite
        )
    # Multiple positions: one standard folder per position.
    logger.info(
        "analysis export: {} positions detected — writing one analysis "
        "folder per position under {}".format(len(groups), out_dir)
    )
    for label, tags, filepaths in groups:
        write_analysis_folder(
            os.path.join(out_dir, label),
            tags,
            filepaths,
            aggregate=aggregate,
            overwrite=overwrite,
        )
    return out_dir


def write_analysis_folder(
    out_dir, tags, filepaths, aggregate=True, overwrite=False
):
    """Write ``start_workflow.py`` + ``src_loc.yaml`` into ``out_dir``.

    Parameters
    ----------
    out_dir : str
        Target folder (created if needed) — typically ``<run_dir>/analysis``.
    tags, filepaths : list of str
        Channel tags and their imaging-data paths (same length / order).
    aggregate : bool, default True
        See :func:`render_start_workflow`.
    overwrite : bool, default False
        When False, an existing ``start_workflow.py`` is left untouched (so a
        re-export never clobbers operator edits) and a warning is logged.

    Returns
    -------
    str
        ``out_dir``.
    """
    if len(tags) != len(filepaths):
        raise ValueError(
            "tags ({}) and filepaths ({}) must have equal length".format(
                len(tags), len(filepaths)
            )
        )
    if not tags:
        raise ValueError("no datasets to export (empty tags/filepaths)")
    os.makedirs(out_dir, exist_ok=True)
    wf_path = os.path.join(out_dir, "start_workflow.py")
    if os.path.exists(wf_path) and not overwrite:
        logger.warning(
            "analysis export: {} already exists; not overwriting (pass "
            "overwrite=True to replace).".format(wf_path)
        )
        return out_dir
    with open(wf_path, "w", encoding="utf-8") as f:
        f.write(render_start_workflow(tags, filepaths, aggregate=aggregate))
    with open(
        os.path.join(out_dir, "src_loc.yaml"), "w", encoding="utf-8"
    ) as f:
        yaml.safe_dump(
            src_loc_info(tags, filepaths),
            f,
            default_flow_style=False,
            sort_keys=False,
        )
    logger.info(
        "analysis export: wrote picasso-workflow folder -> {} "
        "({} channel(s))".format(out_dir, len(tags))
    )
    return out_dir
