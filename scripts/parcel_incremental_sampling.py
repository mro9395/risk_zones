"""Helpers embedded in the standalone parcel-to-household sampling notebook."""

FIELD_COLUMNS = ['parcel_id','cluster_id','boundary_side','draw_order','hh_random',
                 'release','hh_count','hh_number','hh_id','attempts','outcome',
                 'survey_id','dce_block','notes']
OUTCOMES = ['No response','Reject participation','Agreed, but return later',
            'Incomplete survey','Complete survey','Not a house','Not accessible','Other']


def read_book_sheet(path, name):
    if not path.exists():
        return pd.DataFrame()
    book = load_workbook(path, read_only=True, data_only=True)
    try:
        if name not in book.sheetnames:
            return pd.DataFrame()
        rows = list(book[name].values)
        if not rows:
            return pd.DataFrame()
        headers = list(rows[0])
        width = next((i for i, value in enumerate(headers) if value is None), len(headers))
        return pd.DataFrame([row[:width] for row in rows[1:]],
                            columns=headers[:width]).dropna(how='all')
    finally:
        book.close()


def write_book_sheet(path, name, table):
    book = load_workbook(path, keep_vba=True) if path.exists() else Workbook()
    if name in book.sheetnames:
        old = book[name]
        book.remove(old)
    sheet = book.create_sheet(name)
    for row in [list(table.columns), *table.itertuples(index=False, name=None)]:
        sheet.append([None if pd.isna(value) else value for value in row])
    sheet.freeze_panes = 'A2'
    sheet.auto_filter.ref = sheet.dimensions
    for cell in sheet[1]:
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = PatternFill('solid', fgColor='23445B')
    for column in sheet.columns:
        letter = column[0].column_letter
        sheet.column_dimensions[letter].width = min(33, max(13, max(len(str(c.value or '')) for c in column[:80]) + 2))
    if name == 'Contacts':
        for index, value in enumerate(OUTCOMES, start=2):
            sheet.cell(index, 16, value)
        sheet.column_dimensions['P'].hidden = True
        for header, formula in [('outcome', '$P$2:$P$9'), ('dce_block', '"A,B,C"')]:
            idx = FIELD_COLUMNS.index(header) + 1
            letter = sheet.cell(1, idx).column_letter
            rule = DataValidation(type='list', formula1=formula, allow_blank=True)
            sheet.add_data_validation(rule)
            rule.add(f'{letter}2:{letter}10000')
    elif name == 'Reserves':
        idx = list(table.columns).index('released') + 1
        letter = sheet.cell(1, idx).column_letter
        rule = DataValidation(type='list', formula1='"false,true"', allow_blank=False)
        sheet.add_data_validation(rule)
        rule.add(f'{letter}2:{letter}10000')
    if 'Sheet' in book.sheetnames and len(book.sheetnames) > 1:
        book.remove(book['Sheet'])
    book.save(path)
    book.close()

def load_parcel_frame(review_path, boundary_band_m):
    review = gpd.read_file(review_path, layer='parcel_review', fid_as_index=True)
    clusters = gpd.read_file(review_path, layer='study_clusters').set_index('cluster_id')
    if review.crs != clusters.crs or review.crs.to_epsg() != 32614:
        raise ValueError('Parcel and cluster layers must use EPSG:32614.')
    if review.parcel_id.isna().any() or review.parcel_id.str.upper().duplicated().any():
        raise ValueError('Parcel IDs must be present and unique, ignoring letter case.')
    if review.geometry.isna().any() or not review.geometry.is_valid.all():
        raise ValueError('Parcel geometries must be present and valid.')
    if review.cluster_id.isna().any() or not set(review.cluster_id).issubset(clusters.index):
        raise ValueError('A parcel has no matching study cluster.')
    if review.boundary_side.isna().any() or not set(review.boundary_side).issubset({'inside','outside'}):
        raise ValueError('Every parcel needs an inside/outside side.')
    review['boundary_distance_m'] = [row.geometry.representative_point().distance(
        clusters.loc[row.cluster_id].geometry.boundary) for _,row in review.iterrows()]
    frame = review.loc[review.boundary_distance_m.le(boundary_band_m) &
                       review.review_status.ne('deleted')].copy()
    if frame.empty:
        raise ValueError('No parcels are within the boundary band.')
    return review, clusters, frame


def read_primary_clusters(path, expected):
    if not path.exists():
        return None, {}
    table = pd.read_csv(path, dtype={'cluster_id':str})
    required = {'cluster_id','selection_status','primary_inclusion_probability'}
    if not required <= set(table) or table.cluster_id.duplicated().any():
        raise ValueError('Cluster draw CSV is missing fields or has duplicate IDs.')
    primary = table.loc[table.selection_status.eq('primary')].copy()
    if len(primary) < 1 or len(primary) > expected:
        raise ValueError(f'Expected 1–{expected} primary clusters; found {len(primary)}.')
    if len(primary) != expected:
        print(f'Cluster draw CSV currently lists {len(primary)} of {expected} primary clusters.')
    primary['primary_inclusion_probability'] = pd.to_numeric(
        primary.primary_inclusion_probability, errors='coerce')
    if not primary.primary_inclusion_probability.dropna().between(0,1,inclusive='right').all():
        raise ValueError('Invalid primary cluster inclusion probability.')
    known = primary.dropna(subset=['primary_inclusion_probability'])
    return set(primary.cluster_id), dict(zip(known.cluster_id,
                                             known.primary_inclusion_probability))


def stratum_seed(master, stage, cluster_id, side):
    raw = f'{master}|{stage}|{cluster_id}|{side}'.encode()
    return int.from_bytes(hashlib.sha256(raw).digest()[:8], 'big')


def cluster_frame_hash(cluster_frame, cluster_geometry):
    rows = [(str(r.parcel_id).upper(), r.boundary_side, r.geometry.wkb_hex)
            for r in cluster_frame.sort_values('parcel_id').itertuples()]
    payload = json.dumps({'cluster_geometry':cluster_geometry.wkb_hex,'parcels':rows},
                         separators=(',',':'))
    return hashlib.sha256(payload.encode()).hexdigest()


def load_released_reserves(path, prior):
    if path is None or not path.exists():
        raise ValueError('Stage 1 fieldwork workbook is required for Stage 2.')
    released = read_book_sheet(path, 'Reserves')
    if not {'parcel_id','released'} <= set(released) or released.parcel_id.isna().any() or released.parcel_id.str.upper().duplicated().any():
        raise ValueError('Reserve list needs unique parcel_id values and a released column.')
    flags = released.released.fillna('').astype(str).str.strip().str.lower()
    if not flags.isin({'','false','true','0','1','no','yes'}).all():
        raise ValueError('Use true/false in the reserve list released column.')
    released_ids = set(released.loc[flags.isin({'true','1','yes'}),'parcel_id'].str.upper())
    if {'cluster_id','boundary_side','reserve_rank'} <= set(released):
        ordered = released.assign(_flag=flags.isin({'true','1','yes'}),
                                  _rank=pd.to_numeric(released.reserve_rank,errors='coerce'))
        if ordered._rank.isna().any():
            raise ValueError('Reserve ranks must be numeric.')
        for _, group in ordered.groupby(['cluster_id','boundary_side']):
            group = group.sort_values('_rank')
            if group._flag.cumsum().max() and group.loc[group._flag,'_rank'].max() > len(group.loc[group._flag]):
                raise ValueError('Release reserves in rank order within each cluster and side.')
    prior_selected = prior.selected.astype(str).str.lower().eq('true')
    reserve_ids = set(prior.loc[~prior_selected,'parcel_id'].str.upper())
    if not released_ids <= reserve_ids:
        raise ValueError('A released reserve is absent from the frozen Stage 1 reserve list.')
    return released_ids


def draw_one_cluster(cluster_frame, cluster_id, stage, quota_per_side, seed,
                     full_counts, primary_probability):
    rows = []
    balanced_quota = min(quota_per_side,
                         int(cluster_frame.boundary_side.eq('inside').sum()),
                         int(cluster_frame.boundary_side.eq('outside').sum()))
    for side in ('inside','outside'):
        group = cluster_frame.loc[cluster_frame.boundary_side.eq(side)].sort_values('parcel_id').copy()
        if group.empty:
            continue
        rng = np.random.default_rng(stratum_seed(seed, stage, cluster_id, side))
        quota = balanced_quota
        group['random_order'] = rng.permutation(len(group)) + 1
        group['household_draw_u'] = rng.random(len(group))
        group['selected'] = group.random_order.le(quota)
        group['planned_quota'] = quota_per_side
        group['selected_quota'] = quota
        group['capacity_shortfall'] = quota_per_side - quota
        group['within_stage_probability'] = quota / len(group)
        group['primary_cluster_probability'] = primary_probability
        if stage == 1:
            group['overall_inclusion_probability'] = primary_probability * quota / full_counts[side]
        else:
            group['overall_inclusion_probability'] = np.nan
        group['draw_stage'] = stage
        rows.append(group.drop(columns='geometry'))
    return pd.concat(rows, ignore_index=True)


def load_frozen_draw(frame, clusters, stage_dir, stage, quota_per_side, seed):
    """Read the combined draw, or migrate the older per-cluster/legacy files."""
    csv_path = stage_dir/'random_order_and_selection.csv'
    meta_path = stage_dir/'frozen_draw_metadata.json'
    if meta_path.exists() and not csv_path.exists():
        raise ValueError('Incomplete combined frozen draw.')
    if csv_path.exists() and meta_path.exists():
        frozen = pd.read_csv(csv_path, dtype={'parcel_id':str,'cluster_id':str})
        metadata = json.loads(meta_path.read_text(encoding='utf-8'))
        if set(frozen.cluster_id) != set(metadata):
            raise ValueError('Frozen draw CSV and JSON contain different clusters.')
        return frozen, metadata, []

    old_dir = stage_dir/'frozen_clusters'
    old_csvs = sorted(old_dir.glob('*.csv')) if old_dir.exists() else []
    old_jsons = sorted(old_dir.glob('*.json')) if old_dir.exists() else []
    if old_csvs or old_jsons:
        if {p.stem for p in old_csvs} != {p.stem for p in old_jsons}:
            raise ValueError('Incomplete older frozen cluster draw.')
        parts = []
        metadata = {}
        for path in old_csvs:
            part = pd.read_csv(path, dtype={'parcel_id':str,'cluster_id':str})
            meta = json.loads((old_dir/f'{path.stem}.json').read_text(encoding='utf-8'))
            cluster_id = meta['cluster_id']
            if set(part.cluster_id) != {cluster_id} or cluster_id in metadata:
                raise ValueError('Older frozen draw has inconsistent cluster IDs.')
            parts.append(part)
            metadata[cluster_id] = meta
        frozen = pd.concat(parts, ignore_index=True)
        migrated = sorted(metadata)
        return frozen, metadata, migrated

    legacy_path = stage_dir/'random_order_and_selection.csv'
    if not legacy_path.exists():
        return pd.DataFrame(), {}, []
    old = pd.read_csv(legacy_path, dtype={'parcel_id':str,'cluster_id':str})
    required = {'parcel_id','cluster_id','boundary_side','random_order',
                'household_draw_u','selected'}
    if not required <= set(old) or old.parcel_id.str.upper().duplicated().any():
        raise ValueError('Existing draw cannot be migrated safely.')
    parts = []
    metadata = {}
    for cluster_id in sorted(old.cluster_id.unique()):
        full = frame.loc[frame.cluster_id.eq(cluster_id)]
        part = old.loc[old.cluster_id.eq(cluster_id)].copy()
        if full.empty or set(part.parcel_id.str.upper()) != set(full.parcel_id.str.upper()):
            raise ValueError(f'{cluster_id} differs from the existing draw.')
        if part.household_draw_u.isna().any():
            raise ValueError(f'{cluster_id} has no saved household random values.')
        metadata[cluster_id] = {
            'cluster_id':cluster_id,'stage':stage,
            'frame_hash':cluster_frame_hash(full,clusters.loc[cluster_id].geometry),
            'quota_per_side':quota_per_side,'random_seed':seed,
            'released_stage1_reserves':[],
            'allocation_rule':'balanced_initial_release_without_response_inflation',
            'migrated_from_prior_draw':True}
        parts.append(part)
    return pd.concat(parts, ignore_index=True), metadata, sorted(metadata)


def incremental_draw(frame, clusters, output_base, stage, quota_per_side, seed,
                     primary_probabilities, released_file=None):
    stage_dir = output_base / f'stage{stage}'
    stage_dir.mkdir(parents=True, exist_ok=True)
    frozen, metadata, migrated = load_frozen_draw(
        frame, clusters, stage_dir, stage, quota_per_side, seed)
    if not frozen.empty and frozen.parcel_id.str.upper().duplicated().any():
        raise ValueError('Frozen draw has duplicate parcel IDs.')
    prior = None
    released_ids = set()
    if stage == 2:
        prior_path = output_base / 'stage1' / 'random_order_and_selection.csv'
        if not prior_path.exists():
            raise ValueError('Stage 1 must be saved before Stage 2.')
        prior = pd.read_csv(prior_path, dtype={'parcel_id':str,'cluster_id':str})
        released_ids = load_released_reserves(released_file, prior)
    all_parts = []
    added = []
    reused = []
    rebalanced = []
    for cluster_id in sorted(frame.cluster_id.unique()):
        full = frame.loc[frame.cluster_id.eq(cluster_id)].copy()
        frame_hash = cluster_frame_hash(full, clusters.loc[cluster_id].geometry)
        full_counts = {side:int(full.boundary_side.eq(side).sum()) for side in ('inside','outside')}
        available = full.copy()
        if stage == 2:
            old = prior.loc[prior.cluster_id.eq(cluster_id)]
            if old.empty:
                raise ValueError(f'Complete Stage 1 for {cluster_id} before Stage 2.')
            used = set(old.loc[old.selected.astype(str).str.lower().eq('true'),'parcel_id'].str.upper())
            used |= released_ids
            available = available.loc[~available.parcel_id.str.upper().isin(used)].copy()
        released_here = sorted(set(full.parcel_id.str.upper()) & released_ids)
        expected = {'cluster_id':cluster_id,'stage':stage,'frame_hash':frame_hash,
                    'quota_per_side':quota_per_side,'random_seed':seed,
                    'released_stage1_reserves':released_here,
                    'allocation_rule':'balanced_initial_release_without_response_inflation'}
        if cluster_id in metadata:
            saved = metadata[cluster_id]
            if any(saved.get(key) != value for key,value in expected.items()
                   if key not in ('allocation_rule','quota_per_side')):
                raise ValueError(f'{cluster_id} changed after its draw; prior selections were kept. Review the frame.')
            if (saved.get('allocation_rule') == expected['allocation_rule'] and
                    saved.get('quota_per_side') != quota_per_side):
                raise ValueError(f'{cluster_id} initial release quota changed after this draw.')
            part = frozen.loc[frozen.cluster_id.eq(cluster_id)].copy()
            if set(part.parcel_id.str.upper()) != set(available.parcel_id.str.upper()):
                raise ValueError(f'{cluster_id} frozen draw does not match its available frame.')
            if saved.get('allocation_rule') != expected['allocation_rule']:
                balanced_quota = min(quota_per_side,
                                     int(available.boundary_side.eq('inside').sum()),
                                     int(available.boundary_side.eq('outside').sum()))
                old_selected = part.selected.astype(str).str.lower().eq('true')
                new_selected = pd.to_numeric(part.random_order).le(balanced_quota)
                if not old_selected.equals(new_selected):
                    rebalanced.append(cluster_id)
                part['selected'] = new_selected
                part['planned_quota'] = quota_per_side
                part['selected_quota'] = balanced_quota
                part['capacity_shortfall'] = quota_per_side-balanced_quota
                for side in ('inside','outside'):
                    mask = part.boundary_side.eq(side)
                    if mask.any():
                        part.loc[mask,'within_stage_probability'] = balanced_quota/int(mask.sum())
                saved.update(expected)
            metadata[cluster_id] = saved
            reused.append(cluster_id)
        else:
            part = draw_one_cluster(available, cluster_id, stage, quota_per_side, seed,
                                    full_counts, primary_probabilities.get(cluster_id, np.nan))
            metadata[cluster_id] = expected
            added.append(cluster_id)
        part['primary_cluster_probability'] = primary_probabilities.get(cluster_id,np.nan)
        if stage == 1:
            for side in ('inside','outside'):
                mask = part.boundary_side.eq(side)
                if mask.any():
                    selected = int(part.loc[mask,'selected'].astype(str).str.lower().eq('true').sum())
                    part.loc[mask,'overall_inclusion_probability'] = (
                        primary_probabilities.get(cluster_id,np.nan) * selected / full_counts[side])
        all_parts.append(part)
    draw = pd.concat(all_parts, ignore_index=True)
    draw['selected'] = draw.selected.astype(str).str.lower().eq('true')
    if not frozen.empty and set(frozen.cluster_id) - set(draw.cluster_id):
        raise ValueError('A previously drawn cluster is missing from the current parcel frame.')
    draw.to_csv(stage_dir/'random_order_and_selection.csv', index=False)
    (stage_dir/'frozen_draw_metadata.json').write_text(
        json.dumps(metadata,indent=2), encoding='utf-8')
    reserves = draw.loc[~draw.selected].sort_values(['cluster_id','boundary_side','random_order']).copy()
    reserves['reserve_rank'] = reserves.random_order - reserves.selected_quota
    reserve_path = stage_dir/'fieldwork.xlsm'
    old_flags = {}
    if reserve_path.exists():
        previous = read_book_sheet(reserve_path, 'Reserves')
        if 'released' in previous and 'parcel_id' in previous:
            old_flags = dict(zip(previous.parcel_id.astype(str).str.upper(),previous.released.fillna('')))
    reserves['released'] = reserves.parcel_id.str.upper().map(old_flags).fillna('false')
    reserve_columns = ['parcel_id','cluster_id','boundary_side','random_order','reserve_rank','released']
    write_book_sheet(reserve_path, 'Reserves', reserves[reserve_columns])
    return draw, stage_dir, added, reused, migrated, rebalanced


def cluster_summary(review, frame, draw, quota_per_side, primary_ids):
    rows = []
    for cluster_id in sorted(review.cluster_id.unique()):
        subset = frame.loc[frame.cluster_id.eq(cluster_id)]
        drawn = draw.loc[draw.cluster_id.eq(cluster_id)] if draw is not None else pd.DataFrame()
        row = {'cluster_id':cluster_id,
               'listed_parcels':int(review.cluster_id.eq(cluster_id).sum()),
               'within_20m':len(subset),
               'primary_draw':('unknown' if primary_ids is None else
                               'yes' if cluster_id in primary_ids else 'no')}
        for side in ('inside','outside'):
            n = int(subset.boundary_side.eq(side).sum())
            selected = (int((drawn.boundary_side.eq(side) & drawn.selected).sum())
                        if len(drawn) else 0)
            row[f'{side}_frame'] = n
            row[f'{side}_selected'] = selected
            row[f'{side}_reserves'] = max(0,n-selected)
            row[f'{side}_shortfall'] = max(0,quota_per_side-selected)
        rows.append(row)
    return pd.DataFrame(rows)


def save_field_outputs(review, draw, stage_dir, released_ids=None,
                       dce_ready=False, dce_seed=20261126, prior_contacts=None):
    released_ids = set(released_ids or [])
    contact_path = stage_dir / 'fieldwork.xlsm'
    fielded = draw.loc[draw.selected | draw.parcel_id.str.upper().isin(released_ids)].copy()
    fielded['release_type'] = np.where(fielded.selected,'initial','reserve')
    contact = fielded[['parcel_id','cluster_id','boundary_side','random_order',
                       'household_draw_u','release_type']].rename(columns={
                           'random_order':'draw_order','household_draw_u':'hh_random',
                           'release_type':'release'}).copy()
    for name in FIELD_COLUMNS[6:]:
        contact[name] = ''
    previous = read_book_sheet(contact_path, 'Contacts')
    if previous.empty and not contact_path.exists():
        legacy = stage_dir/'field_contact_log_template.csv'
        if legacy.exists():
            previous = pd.read_csv(legacy, dtype=str).rename(columns={
                'random_order':'draw_order','household_draw_u':'hh_random',
                'release_type':'release','eligible_households_count':'hh_count',
                'chosen_household_number':'hh_number','chosen_household_id':'hh_id',
                'contact_attempts':'attempts','contact_outcome':'outcome'})
            if 'eligibility' in previous and previous.eligibility.notna().any():
                raise ValueError('Legacy eligibility entries need manual migration before dropping that column.')
    if not previous.empty:
        previous.parcel_id = previous.parcel_id.astype(str)
        if previous.parcel_id.str.upper().duplicated().any():
            raise ValueError('Duplicate parcel ID in Contacts.')
        removed = previous.loc[~previous.parcel_id.str.upper().isin(contact.parcel_id.str.upper())]
        if len(removed) and removed[[c for c in FIELD_COLUMNS[6:] if c in removed]].notna().any().any():
            raise ValueError('Field entries would be removed from Contacts; review them first.')
        previous = previous.set_index(previous.parcel_id.str.upper())
        for name in FIELD_COLUMNS[6:]:
            if name in previous:
                contact[name] = contact.parcel_id.str.upper().map(previous[name]).fillna('')

    old_blocks = pd.DataFrame() if prior_contacts is None else prior_contacts.copy()
    contact['dce_block'] = contact.dce_block.fillna('').astype(str).str.strip().str.upper()
    before = pd.concat([old_blocks, contact], ignore_index=True)
    before['dce_block'] = before.dce_block.fillna('').astype(str).str.strip().str.upper()
    invalid = contact.loc[contact.dce_block.astype(str).str.strip().ne('') &
                          ~contact.dce_block.astype(str).str.strip().str.upper().isin(['A','B','C'])]
    missing_existing = contact.loc[contact.dce_block.astype(str).str.strip().eq('') &
                                   (contact.survey_id.astype(str).str.strip().ne('') |
                                    contact.outcome.isin(['Incomplete survey','Complete survey']))]
    if len(invalid):
        print('Invalid existing DCE blocks (enter A, B, or C):', sorted(invalid.parcel_id))
    if len(missing_existing):
        print('Previously surveyed/contacted rows missing a paper DCE block:',
              sorted(missing_existing.parcel_id))
    def counts(table):
        valid = table.loc[table.dce_block.isin(['A','B','C'])]
        groups = (before[['cluster_id','boundary_side']].drop_duplicates()
                  .set_index(['cluster_id','boundary_side']).index)
        return (valid.groupby(['cluster_id','boundary_side','dce_block']).size()
                .unstack(fill_value=0)
                .reindex(index=groups, columns=['A','B','C'], fill_value=0))
    def summary(table):
        result = counts(table)
        groups = [table.cluster_id, table.boundary_side]
        result['Assigned'] = result[['A','B','C']].sum(axis=1)
        result['Blank'] = (table.dce_block.eq('').groupby(groups).sum()
                           .reindex(result.index, fill_value=0))
        result['Invalid'] = ((~table.dce_block.isin(['','A','B','C']))
                             .groupby(groups).sum().reindex(result.index, fill_value=0))
        result['A-C spread'] = result[['A','B','C']].max(axis=1) - result[['A','B','C']].min(axis=1)
        return result.rename_axis(index=['Cluster','Side'])
    print('DCE counts before assignment:')
    display(summary(before))
    if dce_ready:
        current = counts(before).to_dict('index')
        skip = set(invalid.parcel_id) | set(missing_existing.parcel_id)
        new = contact.loc[contact.dce_block.astype(str).str.strip().eq('') &
                          ~contact.parcel_id.isin(skip)].sort_values(
                              ['cluster_id','boundary_side','draw_order','parcel_id'])
        for row in new.itertuples():
            key = (row.cluster_id,row.boundary_side)
            tally = current.setdefault(key,{'A':0,'B':0,'C':0})
            least = [block for block in ('A','B','C') if tally[block] == min(tally.values())]
            tie_seed = int.from_bytes(hashlib.sha256(
                f'{dce_seed}|{row.cluster_id}|{row.boundary_side}|{row.parcel_id}'.encode()
            ).digest()[:8], 'big')
            block = least[int(np.random.default_rng(tie_seed).integers(len(least)))]
            contact.loc[contact.parcel_id.eq(row.parcel_id),'dce_block'] = block
            tally[block] += 1
    elif contact.dce_block.eq('').any():
        print('Automatic DCE assignment is off. Set DCE_READY=True after entering paper blocks.')
    after = pd.concat([old_blocks, contact], ignore_index=True).assign(
        dce_block=lambda x:x.dce_block.fillna('').astype(str).str.strip().str.upper())
    print('DCE counts after assignment:')
    after_summary = summary(after)
    baseline = counts(before)
    best_spreads = []
    for key, row in after_summary.iterrows():
        tally = baseline.loc[key, ['A','B','C']].to_numpy(dtype=int).copy()
        new_count = int(row['Assigned'] - tally.sum())
        for _ in range(new_count):
            tally[np.argmin(tally)] += 1
        best_spreads.append(int(tally.max() - tally.min()))
    after_summary['Best spread'] = best_spreads
    after_summary['At best?'] = after_summary['A-C spread'].eq(after_summary['Best spread'])
    display(after_summary)
    if dce_ready and contact.dce_block.eq('').any():
        print('Still blank because their prior block needs manual entry:',
              sorted(contact.loc[contact.dce_block.eq(''),'parcel_id']))
    write_book_sheet(contact_path, 'Contacts', contact[FIELD_COLUMNS])
    fielded_ids = set(fielded.parcel_id)
    selected_geo = review.loc[review.parcel_id.isin(fielded_ids)].copy()
    selected_geo.to_crs(4326).to_file(stage_dir / 'selected_parcels.geojson',driver='GeoJSON')


def show_sample_map(review, clusters, draw, stage_dir, released_ids=None):
    selected_ids = set(draw.loc[draw.selected,'parcel_id'])
    released_ids = set(released_ids or [])
    shown = review.loc[review.parcel_id.isin(set(draw.parcel_id))].copy().to_crs(4326)
    if shown.empty:
        return None
    centre = shown.unary_union.centroid
    sample_map = folium.Map(location=[centre.y,centre.x],zoom_start=12,tiles=None)
    folium.TileLayer('OpenStreetMap',name='OpenStreetMap',show=True).add_to(sample_map)
    outlines = shown[['parcel_id','cluster_id','boundary_side','geometry']]
    folium.GeoJson(outlines.to_json(),name='Parcel frame',show=False,
                   style_function=lambda _: {'color':'#777777','weight':1,'fillOpacity':0},
                   tooltip=folium.GeoJsonTooltip(fields=['parcel_id','cluster_id','boundary_side'])).add_to(sample_map)
    for side,color in [('inside','#c62828'),('outside','#1565c0')]:
        polygons = shown.loc[shown.parcel_id.isin(selected_ids) & shown.boundary_side.eq(side),
                             ['parcel_id','cluster_id','boundary_side','geometry']]
        if len(polygons):
            folium.GeoJson(polygons.to_json(),name=f'Selected {side}',
                           style_function=lambda _,color=color: {'color':color,'weight':2,'fillOpacity':0.25},
                           tooltip=folium.GeoJsonTooltip(fields=['parcel_id','cluster_id'])).add_to(sample_map)
    released = shown.loc[shown.parcel_id.str.upper().isin(released_ids),
                         ['parcel_id','cluster_id','boundary_side','geometry']]
    if len(released):
        folium.GeoJson(released.to_json(),name='Released reserves',
                       style_function=lambda _: {'color':'#ef6c00','weight':2,'fillOpacity':0.3},
                       tooltip=folium.GeoJsonTooltip(fields=['parcel_id','cluster_id'])).add_to(sample_map)
    cluster_shapes = clusters.loc[clusters.index.isin(set(shown.cluster_id))].reset_index().to_crs(4326)
    folium.GeoJson(cluster_shapes[['cluster_id','geometry']].to_json(),name='Risk clusters',
                   style_function=lambda _: {'color':'#2e7d32','weight':2,'fillOpacity':0},
                   tooltip=folium.GeoJsonTooltip(fields=['cluster_id'])).add_to(sample_map)
    folium.LayerControl(collapsed=False).add_to(sample_map)
    return sample_map
