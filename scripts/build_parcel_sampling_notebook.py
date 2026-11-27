"""Build the standalone Colab notebook for incremental parcel sampling."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CELLS = []


def md(source):
    CELLS.append({'cell_type':'markdown','metadata':{},'source':source.splitlines(True)})


def code(source):
    CELLS.append({'cell_type':'code','execution_count':None,'metadata':{},'outputs':[],
                  'source':source.splitlines(True)})


md('''# Parcel and household sampling

Draw parcels near each listed risk boundary. At a selected parcel, list its eligible households and randomly choose one. New clusters can be added later without changing earlier draws.
''')

code('''# Run this cell in a fresh Colab runtime.
%pip -q install geopandas pyogrio shapely folium openpyxl

from pathlib import Path
import hashlib, json, math
import numpy as np
import pandas as pd
import geopandas as gpd
import folium
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation
from IPython.display import display

try:
    from google.colab import drive
    drive.mount('/content/drive', force_remount=False)
    PROJECT_ROOT = Path('/content/drive/MyDrive/Dissertation')
except ImportError:
    PROJECT_ROOT = Path.cwd()
print('Project root:', PROJECT_ROOT)
''')

md('''## Inputs

Put the latest Parcel Review GeoPackage in `MyDrive/Dissertation/data/review/`. The saved 12-cluster draw CSV is useful for first-stage probabilities, but the five listed clusters can be sampled before that file is available.
''')

code('''REVIEW_GPKG = PROJECT_ROOT / 'data/review/cdmx_parcel_review.gpkg'
CLUSTER_DRAW_CSV = PROJECT_ROOT / 'data/output/citywide_population_cluster_draw_frame.csv'
RUN_LABEL = 'study_2026'  # keep this unchanged when adding clusters
OUTPUT_BASE = PROJECT_ROOT / 'data/output/parcel_household_sample' / RUN_LABEL
DRAW_STAGE = 1  # use 2 only for the optional later expansion
RUN_DRAW = True
STAGE1_FIELDWORK = OUTPUT_BASE / 'stage1/fieldwork.xlsm'
DCE_READY = False  # set True after entering all existing paper DCE blocks in Contacts
DCE_SEED = 20261126

EXPECTED_PRIMARY_CLUSTERS = 12
BOUNDARY_BAND_M = 20.0
STAGE1_COMPLETED_TARGET = 200
STAGE2_ADDITIONAL_COMPLETED_TARGET = 200
INITIAL_PARCEL_RELEASE_TARGET = 200  # initial contacts; release reserves after field outcomes
PLANNING_RESPONSE_RATE = 0.50
RANDOM_SEED = 20261120

if not REVIEW_GPKG.exists():
    raise FileNotFoundError(f'Copy the current review GeoPackage to {REVIEW_GPKG}')
if DRAW_STAGE not in (1,2) or not 0 < PLANNING_RESPONSE_RATE <= 1:
    raise ValueError('Check DRAW_STAGE and PLANNING_RESPONSE_RATE.')
''')

code((ROOT/'scripts/parcel_incremental_sampling.py').read_text(encoding='utf-8'))

code('''review, clusters, frame = load_parcel_frame(REVIEW_GPKG, BOUNDARY_BAND_M)
primary_ids, primary_probabilities = read_primary_clusters(
    CLUSTER_DRAW_CSV, EXPECTED_PRIMARY_CLUSTERS)
listed_ids = set(frame.cluster_id)
if primary_ids is None:
    print('Cluster draw CSV absent: sampling listed clusters; first-stage probabilities are unavailable.')
else:
    outside_primary = sorted(listed_ids - primary_ids)
    if outside_primary:
        print('Listed clusters absent from the 12 primary draw:', outside_primary)
    print('Primary clusters listed so far:', len(listed_ids & primary_ids), 'of', EXPECTED_PRIMARY_CLUSTERS)
target = STAGE1_COMPLETED_TARGET if DRAW_STAGE == 1 else STAGE2_ADDITIONAL_COMPLETED_TARGET
estimated_total_contacts = math.ceil(target / PLANNING_RESPONSE_RATE)
quota_per_side = INITIAL_PARCEL_RELEASE_TARGET // (2 * EXPECTED_PRIMARY_CLUSTERS)
if quota_per_side < 1:
    raise ValueError('Initial release target is too small for all cluster sides.')
print('Initial release:', quota_per_side, 'per cluster and side, up to',
      quota_per_side * 2 * EXPECTED_PRIMARY_CLUSTERS, 'balanced contacts across all 12 clusters.')
print('The remaining', INITIAL_PARCEL_RELEASE_TARGET - quota_per_side * 2 * EXPECTED_PRIMARY_CLUSTERS,
      'initial contacts and later nonresponses can be covered from reserves.')
print('At the planning response rate, about',estimated_total_contacts,
      'total contacts may be needed for',target,'completed interviews.')
print('Unreviewed rows in listed clusters:',
      int(review.review_status.eq('unreviewed').sum()))
display(cluster_summary(review, frame, None, quota_per_side, primary_ids))
''')

md('''## Draw and fieldwork

The workbook `stage1/fieldwork.xlsm` has Contacts and Reserves tabs. Enter your existing paper DCE blocks in Contacts first, then set `DCE_READY=True` and rerun. The DCE tables show A/B/C, blanks, and whether the final counts are as balanced as possible. If a parcel is ineligible, mark the next parcel on the same cluster and side `released=true` in Reserves. With `H` eligible households, interview household number `floor(hh_random × H) + 1` from a fixed listing order.
''')

code('''if RUN_DRAW:
    draw, stage_dir, added, reused, migrated, rebalanced = incremental_draw(
        frame, clusters, OUTPUT_BASE, DRAW_STAGE, quota_per_side, RANDOM_SEED,
        primary_probabilities,
        STAGE1_FIELDWORK if DRAW_STAGE == 2 else None)
    released_ids = (load_released_reserves(STAGE1_FIELDWORK,draw)
                    if DRAW_STAGE == 1 else set())
    prior_contacts = (read_book_sheet(STAGE1_FIELDWORK,'Contacts') if DRAW_STAGE == 2
                      else None)
    save_field_outputs(review, draw, stage_dir, released_ids,
                       DCE_READY, DCE_SEED, prior_contacts)
    summary = cluster_summary(review, frame, draw, quota_per_side, primary_ids)
    summary.to_csv(stage_dir/'cluster_sampling_summary.csv',index=False)
    print('New cluster draws:', added, '| Preserved cluster draws:', reused)
    if migrated:
        print('Migrated older draw files, preserving their random order:', migrated)
    if rebalanced:
        print('Balanced inside/outside selections using saved random ranks:', rebalanced)
    print('Selected parcels:', int(draw.selected.sum()), '| Reserves:', int((~draw.selected).sum()))
    display(summary)
    print('Editable workbook:', stage_dir/'fieldwork.xlsm')
else:
    draw = None
    print('Set RUN_DRAW=True to save the random selection.')
''')

code('''if draw is not None:
    sample_map = show_sample_map(review, clusters, draw, stage_dir,
                                 released_ids if DRAW_STAGE == 1 else None)
    display(sample_map)
    print('Interactive map displayed above; it is not saved as a separate file.')
''')

notebook = {'cells':CELLS,
            'metadata':{'kernelspec':{'display_name':'Python 3','language':'python','name':'python3'},
                        'language_info':{'name':'python'}},
            'nbformat':4,'nbformat_minor':5}
target = ROOT/'parcel_household_sampling_colab.ipynb'
target.write_text(json.dumps(notebook,ensure_ascii=False,indent=1)+'\n',encoding='utf-8')
print(target)
