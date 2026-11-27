"""Verify frozen parcel draws, workbook releases, and DCE allocation."""
from pathlib import Path
from tempfile import TemporaryDirectory
import hashlib
import json

import geopandas as gpd
import numpy as np
import pandas as pd
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

root = Path(__file__).resolve().parents[1]
notebook = json.loads((root/'parcel_household_sampling_colab.ipynb').read_text(encoding='utf-8'))
assert len(notebook['cells']) == 9
assert 'STAGE1_FIELDWORK' in ''.join(notebook['cells'][3]['source'])
reports = []
ns = dict(Path=Path, pd=pd, np=np, gpd=gpd, hashlib=hashlib, json=json,
          Workbook=Workbook, load_workbook=load_workbook, Font=Font,
          PatternFill=PatternFill, DataValidation=DataValidation,
          display=lambda table:reports.append(table.copy()))
exec(compile(''.join(notebook['cells'][4]['source']), 'helpers', 'exec'), ns)
review, clusters, frame = ns['load_parcel_frame'](root/'data/review/cdmx_parcel_review.gpkg', 20)

with TemporaryDirectory() as folder:
    base = Path(folder)
    first, stage, added, reused, _, _ = ns['incremental_draw'](
        frame, clusters, base, 1, 8, 20261120, {})
    assert len(added) == 5 and not reused and first.selected.sum() == 78
    ns['save_field_outputs'](review, first, stage)
    assert len(reports) == 2
    assert int(reports[-1]['Blank'].sum()) == 78
    assert {'A','B','C','Assigned','Blank','Invalid','A-C spread'} <= set(reports[-1])
    path = stage/'fieldwork.xlsm'
    contacts = ns['read_book_sheet'](path, 'Contacts')
    reserves = ns['read_book_sheet'](path, 'Reserves')
    assert len(contacts) == 78 and len(reserves) == int((~first.selected).sum())
    assert 'eligibility' not in contacts and {'dce_block','notes','outcome'} <= set(contacts)
    assert set(reserves.released) == {'false'}

    wb = load_workbook(path, keep_vba=True)
    sheet = wb['Contacts']
    cols = {cell.value:cell.column for cell in sheet[1] if cell.value}
    sheet.cell(2, cols['dce_block'], 'B')
    sheet.cell(2, cols['survey_id'], 'paper-001')
    sheet.cell(3, cols['survey_id'], 'paper-002')
    sheet.cell(4, cols['outcome'], 'Agreed, but return later')
    wb.save(path)
    wb.close()
    again, _, added, reused, _, _ = ns['incremental_draw'](
        frame, clusters, base, 1, 8, 20261120, {})
    assert not added and len(reused) == 5
    assert set(first.loc[first.selected,'parcel_id']) == set(again.loc[again.selected,'parcel_id'])
    ns['save_field_outputs'](review, again, stage, dce_ready=True)
    contacts = ns['read_book_sheet'](path, 'Contacts')
    assert pd.isna(contacts.loc[1,'dce_block'])
    assert contacts.loc[2,'dce_block'] in {'A','B','C'}
    assert int(reports[-1]['Blank'].sum()) == 1
    wb = load_workbook(path, keep_vba=True)
    wb['Contacts'].cell(3, cols['dce_block'], 'A')
    wb.save(path)
    wb.close()
    ns['save_field_outputs'](review, again, stage, dce_ready=True)
    contacts = ns['read_book_sheet'](path, 'Contacts')
    assert contacts.loc[0,'dce_block'] == 'B' and contacts.dce_block.isin(['A','B','C']).all()
    counts = (contacts.groupby(['cluster_id','boundary_side','dce_block']).size()
              .unstack(fill_value=0).reindex(columns=['A','B','C'],fill_value=0))
    assert int(reports[-1]['Blank'].sum()) == 0
    assert reports[-1]['At best?'].all()
    assert all(row.max()-row.min() == reports[-1].loc[key,'A-C spread']
               for key,row in counts.iterrows())

    wb = load_workbook(path, keep_vba=True)
    sheet = wb['Reserves']
    cols = {cell.value:cell.column for cell in sheet[1] if cell.value}
    reserve_id = sheet.cell(2, cols['parcel_id']).value
    sheet.cell(2, cols['released'], 'true')
    wb.save(path)
    wb.close()
    third, _, _, _, _, _ = ns['incremental_draw'](
        frame, clusters, base, 1, 8, 20261120, {})
    released = ns['load_released_reserves'](path, third)
    assert released == {reserve_id.upper()}
    ns['save_field_outputs'](review, third, stage, released, dce_ready=True)
    contacts = ns['read_book_sheet'](path, 'Contacts')
    assert len(contacts) == 79 and contacts.dce_block.isin(['A','B','C']).all()
    assert contacts.loc[contacts.parcel_id.eq(reserve_id),'release'].iloc[0] == 'reserve'
    second, _, _, _, _, _ = ns['incremental_draw'](
        frame, clusters, base, 2, 8, 20261120, {}, path)
    assert reserve_id not in set(second.parcel_id)
    assert not (stage/'reserve_parcel_order.csv').exists()
    assert not (stage/'field_contact_log_template.csv').exists()
    print('Workbook incremental sampling and DCE allocation passed')
