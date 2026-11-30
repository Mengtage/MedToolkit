"""Stage 6.5: 10-Dimension Clinical Evidence Data Charting (PICO + 4W Intervention + MCID + Reliability + Critique).

Bridges full-text screening / study mapping and manuscript synthesis so that PaperWriter
never falls back to single-sentence English abstract truncation or study-by-study bullet lists.
"""
import json
import uuid
from .core import canonical, now
from .fulltext import json_hash, validate_evidence
from .screening_autopilot import _find_verbatim_quote


CHARTING_DIMENSIONS = (
    'population',
    'intervention',
    'comparator',
    'outcomes',
    'effect_size_and_mcid',
    'reliability',
    'authors_interpretation',
    'advantages_and_limitations',
    'innovations_and_value',
    'thematic_axis',
)

INTERVENTION_4W_KEYS = ('what', 'when', 'how', 'why')


# No study-specific answers belong in the extraction engine.
FIELD_PATHS = tuple(d for d in CHARTING_DIMENSIONS if d != 'intervention') + tuple('intervention.' + k for k in INTERVENTION_4W_KEYS)
MISSING = '[待补数据提取]'


def _extract_general_10d_from_record(rec, study_ids=None):
    """Prepare an explicitly incomplete extraction form; never infer clinical facts."""
    return {d: ({k: MISSING for k in INTERVENTION_4W_KEYS} if d == 'intervention' else MISSING)
            for d in CHARTING_DIMENSIONS}


def field_value(entry, path):
    if path.startswith('intervention.'):
        return entry['intervention'][path.split('.')[1]]
    return entry[path]


def validate_charting_entry(entry, record=None):
    """Validate field-level provenance. Source matching is NOT semantic verification."""
    required = set(CHARTING_DIMENSIONS) | {'record_id', 'study_ids', 'locator', 'quote', 'field_evidence', 'source_sha256'}
    if not isinstance(entry, dict) or set(entry) - {'extraction'} != required:
        raise ValueError('数据提取须使用字段级证据结构；旧版本需重新核验')
    if not isinstance(entry['intervention'], dict) or set(entry['intervention']) != set(INTERVENTION_4W_KEYS):
        raise ValueError('干预须包含 what, when, how, why')
    if not isinstance(entry['field_evidence'], dict) or set(entry['field_evidence']) != set(FIELD_PATHS):
        raise ValueError('每个数据提取字段须有独立来源与状态')
    if record is not None:
        from .fulltext import validate_snapshot
        validate_snapshot(record.get('fulltext'))
        if entry['source_sha256'] != record['fulltext']['text_sha256']:
            raise ValueError('数据提取来源版本已变化')
    for path in FIELD_PATHS:
        value = field_value(entry, path)
        meta = entry['field_evidence'][path]
        if not isinstance(value, str) or not value.strip() or len(value) > 3000:
            raise ValueError('字段须为非空文本或显式缺失标记')
        if not isinstance(meta, dict) or meta.get('status') not in ('missing', 'candidate', 'verified', 'not_reported', 'not_applicable', 'conflict'):
            raise ValueError('字段证据状态无效')
        status = meta['status']
        sources = meta.get('sources', [])
        if not isinstance(sources, list):
            raise ValueError('字段来源须为列表')
        if status in ('missing', 'conflict'):
            if value != MISSING:
                raise ValueError('缺失或冲突字段不得填入肯定事实')
        elif status in ('candidate', 'verified'):
            if not sources or value == MISSING:
                raise ValueError('提取事实必须绑定原文片段')
        if status in ('verified', 'not_reported', 'not_applicable'):
            if not meta.get('reviewed_by') or not meta.get('review_note'):
                raise ValueError('已核验或不适用判断须记录复核者及依据')
        alternatives = meta.get('alternatives', [])
        if not isinstance(alternatives,list):
            raise ValueError('冲突候选须为列表')
        if status == 'conflict' and len(alternatives)<2:
            raise ValueError('冲突字段须保留至少两个候选值')
        for alternative in alternatives:
            if not isinstance(alternative,dict) or not isinstance(alternative.get('value'),str) or not alternative['value'].strip() or not isinstance(alternative.get('sources'),list) or not alternative['sources']:
                raise ValueError('冲突候选须保留值和来源')
            sources = sources + alternative['sources']
        for source in sources:
            if not isinstance(source, dict) or not source.get('locator') or not source.get('quote'):
                raise ValueError('字段来源须含定位和逐字引文')
            if record is not None:
                validate_evidence(record, source['locator'], source['quote'])


def _call_configured_llm_charter(records_payload):
    from .llm_json import call_json
    output = call_json(
        "从给出的全文分段提取临床证据，不补造未报告内容。页码沿用原文，引用必须位于当前分段。返回JSON对象{charting: [...]}。"
        "每条包含record_id及fields对象。fields键为指定字段路径，每个值为"
        "{value: 中文事实, sources: [{locator: p:页码, quote: 原文逐字片段}]}。"
        "没有证据的字段省略。保留否定，不把统计显著等同于临床意义；不要将推测当作作者解释。",
        {'field_paths':FIELD_PATHS,'records':records_payload})
    return output.get('charting')


class DataChartingService:
    """Persistent, hash-chained 10-dimension PICO & methodological critique data charting service."""
    def __init__(self, service):
        self.service = service
        self.store = service.store
        with self.store.db() as db:
            db.execute('CREATE TABLE IF NOT EXISTS charting_events(sequence INTEGER PRIMARY KEY AUTOINCREMENT, review TEXT NOT NULL, event TEXT NOT NULL)')

    def events(self, review, db=None):
        if db is None:
            with self.store.db() as db:
                return self.events(review, db)
        rows = [json.loads(r[0]) for r in db.execute('SELECT event FROM charting_events WHERE review=? ORDER BY sequence', (review,))]
        previous = ''
        for event in rows:
            if event['previous_hash'] != previous or json_hash({k: v for k, v in event.items() if k != 'event_hash'}) != event['event_hash']:
                raise ValueError('10维数据提取审计链损坏')
            previous = event['event_hash']
        return rows

    def state(self, review, actor):
        study_state = self.service.studies.state(review, actor)
        if study_state['pending_final']:
            raise ValueError('请先完成全部全文裁决')
        if not study_state['mapping_valid']:
            raise ValueError('请先完成并确认报告—研究（Report-to-Study）实体映射')
        events = self.events(review)
        last = events[-1] if events else None
        valid = bool(
            last
            and last.get('schema') == 'medtoolkit-field-evidence-v2'
            and last['screening_event_hash'] == study_state['screening_event_hash']
            and last['mapping_event_hash'] == study_state['mapping_event_hash']
        )
        with self.store.db() as db:
            project = self.service.ledger._events(db,review)[0]['project_id']
        return {
            'project': project,
            'review': review,
            'screening_event_hash': study_state['screening_event_hash'],
            'mapping_event_hash': study_state['mapping_event_hash'],
            'charting_event_hash': last['event_hash'] if last else '',
            'charting_valid': valid,
            'records': study_state['records'],
            'mappings': study_state['mappings'],
            'charting': last['charting'] if valid else [],
            'history': events,
        }

    def extract(self, review, actor, mode='auto', save=False):
        if mode not in ('auto', 'structured', 'llm'):
            raise ValueError('数据提取模式仅支持 auto、structured 或 llm')
        st = self.state(review, actor)
        map_by_rid = {m['record_id']: m['study_ids'] for m in st['mappings']}
        rec_by_rid = {r['record_id']: r['record'] for r in st['records']}

        charting_rows = []
        for r in st['records']:
            rid = r['record_id']
            rec = rec_by_rid[rid]
            from .fulltext import validate_snapshot
            validate_snapshot(rec.get('fulltext'))
            base = _extract_general_10d_from_record(rec)
            fields = {path: {'status': 'missing', 'sources': []} for path in FIELD_PATHS}
            extraction = None
            if mode in ('auto', 'llm'):
                from .charting_chunks import extract as extract_chunks
                variants, extraction = extract_chunks(rec,rid,FIELD_PATHS,_call_configured_llm_charter,
                    store=self.store,project=st.get('project'))
                for path, alternatives in variants.items():
                    if not alternatives:
                        continue
                    if len(alternatives)>1:
                        fields[path]={'status':'conflict','sources':[], 'alternatives':alternatives,'method':'llm'}
                        continue
                    item=alternatives[0]
                    if path.startswith('intervention.'):
                        base['intervention'][path.split('.')[1]]=item['value']
                    else:
                        base[path]=item['value']
                    fields[path]={'status':'candidate','sources':item['sources'],'chunk_ids':item['chunk_ids'],'method':'llm'}
            loc, quote = _find_verbatim_quote(rec)
            entry = {'record_id': rid, 'study_ids': map_by_rid.get(rid, [rid]),
                     'locator': loc, 'quote': quote, **base, 'field_evidence': fields,
                     'source_sha256': rec['fulltext']['text_sha256']}
            if extraction is not None:
                entry['extraction']=extraction
            validate_charting_entry(entry, rec)
            charting_rows.append(entry)

        if save is True:
            saved = self.save(
                review=review,
                actor=actor,
                charting=charting_rows,
                screening_event_hash=st['screening_event_hash'],
                mapping_event_hash=st['mapping_event_hash'],
                charting_event_hash=st['charting_event_hash'],
                confirmed=True,
            )
            return {'review': review, 'charting': charting_rows, 'saved': True, **saved}
        return {
            'review': review,
            'screening_event_hash': st['screening_event_hash'],
            'mapping_event_hash': st['mapping_event_hash'],
            'charting_event_hash': st['charting_event_hash'],
            'charting': charting_rows,
            'saved': False,
        }

    def save(self, review, actor, charting, screening_event_hash, mapping_event_hash, charting_event_hash='', confirmed=False):
        if confirmed is not True:
            raise ValueError('请确认10维临床证据数据提取表（Data Charting）')
        st = self.state(review, actor)
        if not isinstance(charting, list) or not charting:
            raise ValueError('需要非空的10维数据提取列表')
        rec_by_rid = {r['record_id']: r['record'] for r in st['records']}
        map_by_rid = {m['record_id']: m['study_ids'] for m in st['mappings']}
        seen = set()
        for row in charting:
            if not isinstance(row, dict) or 'record_id' not in row:
                raise ValueError('数据提取条目缺少record_id')
            rid = row['record_id']
            if rid not in rec_by_rid or rid in seen:
                raise ValueError('10维数据提取须覆盖每篇最终纳入报告且不可重复')
            seen.add(rid)
            validate_charting_entry(row, rec_by_rid[rid])
            for meta in row['field_evidence'].values():
                if meta['status'] in ('verified', 'not_reported', 'not_applicable') and meta['reviewed_by'] != actor:
                    raise ValueError('字段复核者须为当前提交者，不能冒用其他复核者')
            if row['study_ids'] != map_by_rid[rid]:
                raise ValueError('数据提取中的研究ID须与当前已确认的研究映射一致')
        if seen != set(rec_by_rid):
            raise ValueError('不能遗漏任何已纳入报告的10维数据提取')

        with self.store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            cur_st = self.state(review, actor)
            if cur_st['screening_event_hash'] != screening_event_hash or cur_st['mapping_event_hash'] != mapping_event_hash:
                raise ValueError('全文裁决或研究映射已变化，请刷新后重新核对')
            events = self.events(review, db)
            if (events[-1]['event_hash'] if events else '') != charting_event_hash:
                raise ValueError('10维数据提取表已有新版本，请刷新后再修订')
            event = {
                'event_id': uuid.uuid4().hex,
                'review_id': review,
                'actor': actor,
                'timestamp': now(),
                'screening_event_hash': screening_event_hash,
                'mapping_event_hash': mapping_event_hash,
                'charting': charting,
                'previous_hash': charting_event_hash,
                'schema': 'medtoolkit-field-evidence-v2',
            }
            event['event_hash'] = json_hash(event)
            db.execute('INSERT INTO charting_events(review,event) VALUES(?,?)', (review, canonical(event)))
        return {'event_hash': event['event_hash'], 'charted_count': len(charting)}
