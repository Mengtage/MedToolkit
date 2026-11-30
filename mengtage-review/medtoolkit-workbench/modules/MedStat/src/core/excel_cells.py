"""Retain unresolved XLSX cells instead of silently treating them as missing."""
from io import BytesIO
from openpyxl import load_workbook
import pandas as pd

from .analysis_data import ISSUE_PREFIX

def read_xlsx_cells(file, sheet):
    file.seek(0)
    raw = file.read()
    source = load_workbook(BytesIO(raw), data_only=False)
    cached = load_workbook(BytesIO(raw), data_only=True)
    try:
        ws, values = source[sheet], cached[sheet]
        occupied = [cell for row in ws for cell in row if cell.value is not None]
        width = max((cell.column for cell in occupied), default=0)
        height = max((cell.row for cell in occupied), default=0)
        headers = [ws.cell(1, c).value if ws.cell(1,c).value is not None else '' for c in range(1,width+1)]
        rows, issues, formulas = [], [], []
        for r in range(2,height+1):
            row = []
            for c in range(1,width+1):
                cell, value = ws.cell(r,c), values.cell(r,c)
                result = value.value
                reason = None
                if cell.data_type == 'f':
                    formulas.append({'cell':cell.coordinate,'formula':str(cell.value),'cached':result is not None})
                    if result is None: reason = '公式无缓存'
                    elif value.data_type == 'e': reason = '公式计算错误'
                elif cell.data_type == 'e': reason = '单元格错误'
                if reason:
                    original = str(cell.value)
                    detail = str(result) if result is not None else original
                    result = f'{ISSUE_PREFIX}{reason}】{detail}'
                    issues.append({'cell':cell.coordinate,'source_row':r,'source_column':c,'reason':reason,'original':original,'cached_value':value.value,'marker':result})
                row.append('' if result is None else result)
            rows.append(row)
        frame = pd.DataFrame(rows,columns=range(width))
        for column in frame:
            if isinstance(frame[column].dtype,pd.StringDtype):frame[column]=frame[column].astype(object)
        return headers, frame, issues, formulas
    finally:
        source.close();cached.close()


def read_xls_cells(file, sheet):
    """Audit BIFF5/8 cells, including formula records absent from xlrd's cell API."""
    import struct
    import xlrd
    from datetime import datetime, time
    from openpyxl.utils.cell import get_column_letter
    file.seek(0)
    book = xlrd.open_workbook(file_contents=file.read(), on_demand=True)
    try:
        if book.biff_version not in (50,70,80):
            raise ValueError('此旧版XLS不支持单元格审计，请另存为XLSX后导入')
        ws = book.sheet_by_name(sheet)
        # xlrd exposes cached values, not formula provenance. Scan the selected
        # worksheet's bounded BIFF records without changing its parser position.
        pos = book._sh_abs_posn[book.sheet_names().index(sheet)]
        formulas_by_cell = {}
        while pos+4 <= len(book.mem):
            code, length = struct.unpack_from('<HH',book.mem,pos);pos += 4
            if pos+length > len(book.mem):raise ValueError('XLS记录不完整，无法审计')
            record = book.mem[pos:pos+length];pos += length
            if code == 0x000A:break
            if code in (0x0006,0x0206,0x0406):
                if len(record)<22:raise ValueError('XLS公式记录不完整')
                row,col=struct.unpack_from('<HH',record)
                count=struct.unpack_from('<H',record,20)[0]
                if 22+count>len(record):raise ValueError('XLS公式内容不完整')
                formulas_by_cell[(row,col)]={'cell':f'{get_column_letter(col+1)}{row+1}',
                    'formula_tokens_hex':record[22:22+count].hex()}
        else:raise ValueError('XLS工作表缺少结束记录')
        def value_at(r,c):
            cell=ws.cell(r,c)
            if cell.ctype in (xlrd.XL_CELL_EMPTY,xlrd.XL_CELL_BLANK):return ''
            if cell.ctype==xlrd.XL_CELL_DATE:
                parts=xlrd.xldate_as_tuple(cell.value,book.datemode)
                return time(*parts[3:]) if parts[:3]==(0,0,0) else datetime(*parts)
            if cell.ctype==xlrd.XL_CELL_BOOLEAN:return bool(cell.value)
            if cell.ctype==xlrd.XL_CELL_NUMBER and cell.value.is_integer():return int(cell.value)
            return cell.value
        headers=[value_at(0,c) for c in range(ws.ncols)]
        rows=[];issues=[];formulas=[]
        for r in range(1,ws.nrows):
            row=[]
            for c in range(ws.ncols):
                cell=ws.cell(r,c);value=value_at(r,c);formula=formulas_by_cell.get((r,c));reason=None
                if formula:
                    formula=dict(formula,cached=value!='',cached_type=cell.ctype);formulas.append(formula)
                    if value=='':reason='XLS公式缓存为空，需核对'
                if cell.ctype==xlrd.XL_CELL_ERROR:
                    value=xlrd.error_text_from_code.get(cell.value,f'错误码{cell.value}')
                    reason='公式计算错误' if formula else '单元格错误'
                if reason:
                    coordinate=f'{get_column_letter(c+1)}{r+1}'
                    original=value if value!='' else f'公式单元格{coordinate}'
                    marker=f'{ISSUE_PREFIX}{reason}】{original}'
                    issues.append({'cell':coordinate,'source_row':r+1,'source_column':c+1,'reason':reason,
                        'original':original,'cached_value':value,'marker':marker})
                    value=marker
                row.append(value)
            rows.append(row)
        return headers,pd.DataFrame(rows,columns=range(ws.ncols)),issues,formulas
    finally:
        book.release_resources()
