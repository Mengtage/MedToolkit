"""
数据导入模块
"""

import pandas as pd
import os
import re
import hashlib
import json
from io import BytesIO
from werkzeug.datastructures import FileStorage


class DataImporter:
    """
    数据导入类，支持 CSV 和 Excel 文件导入
    """
    
    def __init__(self):
        self.allowed_extensions = {'csv', 'xlsx', 'xls', 'sav', 'zsav'}
        self.metadata = {}
        from ..analysis.quality_control import MissingDataAnalyzer
        self.na_values = list(MissingDataAnalyzer.DEFAULT_TEXT_CODES)
    
    def is_allowed_file(self, filename):
        """
        检查文件扩展名是否允许
        """
        return '.' in filename and filename.rsplit('.', 1)[1].lower() in self.allowed_extensions
    
    def read_file(self, file, filename, sheet_name=None):
        """
        从文件对象读取数据
        
        Parameters:
        -----------
        file : FileStorage or file-like object
            文件对象
        filename : str
            文件名
            
        Returns:
        --------
        pd.DataFrame
            读取的数据
        """
        if not self.is_allowed_file(filename):
            raise ValueError(f"不支持的文件格式: {filename}")
        
        self.metadata = {}
        self.raw_dataframe = None
        file_ext = filename.rsplit('.', 1)[1].lower()
        
        try:
            raw_headers = None
            if file_ext == 'csv':
                raw_headers = pd.read_csv(file,header=None,nrows=1,na_filter=False,keep_default_na=False).iloc[0].tolist()
                file.seek(0)
                df = pd.read_csv(
                    file,
                    na_filter=False,
                    keep_default_na=False
                )
            elif file_ext in ('sav', 'zsav'):
                import pyreadstat
                import tempfile
                with tempfile.NamedTemporaryFile(suffix='.'+file_ext) as temp:
                    temp.write(file.read());temp.flush()
                    df, meta = pyreadstat.read_sav(temp.name, apply_value_formats=False, user_missing=True)
                self.metadata = {'format': 'SPSS', 'variable_labels': meta.column_names_to_labels,
                    'value_labels': meta.variable_value_labels, 'missing_ranges': meta.missing_ranges,
                    'variable_measure': meta.variable_measure,
                    'missing_policy': 'SPSS用户定义缺失值按文件定义转换为空值；数值编码保留，标签单独保存。'}
                self.raw_dataframe = df.copy(deep=True)
                for column, ranges in meta.missing_ranges.items():
                    for bounds in ranges:
                        df.loc[df[column].between(bounds['lo'], bounds['hi']), column] = float('nan')
            else:
                book = pd.ExcelFile(file)
                if sheet_name is not None and sheet_name not in book.sheet_names:
                    raise ValueError('所选工作表不存在')
                selected = sheet_name if sheet_name is not None else book.sheet_names[0]
                raw_headers = pd.read_excel(book,sheet_name=selected,header=None,nrows=1,keep_default_na=False,na_filter=False).iloc[0].tolist()
                df = pd.read_excel(book, sheet_name=selected, keep_default_na=False, na_filter=False)
                self.metadata = {'format': 'Excel', 'sheet_names': book.sheet_names, 'selected_sheet': selected}
                if file_ext in ('xlsx','xls'):
                    from .excel_cells import read_xlsx_cells, read_xls_cells
                    parsed_df = df
                    reader=read_xlsx_cells if file_ext=='xlsx' else read_xls_cells
                    raw_headers, df, issues, formulas = reader(file, selected)
                    self.raw_dataframe = df.copy(deep=True)
                    affected = {issue['source_column']-1 for issue in issues}
                    for index in range(min(len(parsed_df.columns),len(df.columns))):
                        if index not in affected:
                            df[index] = parsed_df.iloc[:,index].reindex(df.index)
                    self.metadata.update(excel_cell_issues=issues, excel_formulas=formulas)



            
            if df.empty:
                raise ValueError('数据表为空')
            headers = [str(c) for c in (raw_headers if raw_headers is not None else df.columns)]
            headers += [''] * (len(df.columns)-len(headers))
            if len(headers)!=len(df.columns):raise ValueError('表头与数据列数不一致，请检查空表头和合并单元格')
            fields=[];used=set();names=[]
            reserved=set(headers)
            for index, name in enumerate(headers):
                ambiguous=not name.strip() or headers.count(name)>1
                label=(name if name.strip() else '未命名')+f'〔第{index+1}列〕' if ambiguous else name
                while label in used or (ambiguous and label in reserved):label+='·'
                used.add(label);names.append(label)
                identity=hashlib.sha256(json.dumps([self.metadata.get('selected_sheet',''),index,name],ensure_ascii=False).encode()).hexdigest()[:24]
                fields.append(dict(field_id=identity,column=label,original_name=name,source_column=index+1,ambiguous_header=ambiguous))
            df.columns=names
            self.metadata['fields']=fields
            self.metadata['header_note']='重名或空表头以来源列位置区分；规则不会合并这些字段。'
            if self.raw_dataframe is None:
                self.raw_dataframe = df.copy(deep=True)
            self.raw_dataframe.columns = list(df.columns)
            from ..analysis.quality_control import MissingDataAnalyzer
            normalized = MissingDataAnalyzer(df).normalized_data()
            changed = normalized.isna() & ~df.isna()
            self.metadata['text_missing_normalization'] = {
                'default_codes': self.na_values,
                'converted_counts': {c: int(changed[c].sum()) for c in df if changed[c].any()},
                'preserved_semantic_values': ['无', '不适用', 'unknown', 'none', '-', '.', '-999', '-9999'],
            }
            # Recover numeric dtype after textual missing tokens are removed,
            # only when every observed value parses; never coerce anomalous values.
            for col in normalized:
                if normalized[col].dtype == object or pd.api.types.is_string_dtype(normalized[col].dtype):
                    observed = normalized[col].dropna()
                    leading_zero_code = any(isinstance(v, str) and re.fullmatch(r'[+-]?0[0-9]+', v.strip()) for v in observed)
                    if len(observed) and not leading_zero_code and all(isinstance(v, (str, int, float)) for v in observed):
                        try:
                            normalized[col] = pd.to_numeric(normalized[col], errors='raise')
                        except (TypeError, ValueError):
                            pass
            df = normalized
            self.metadata.setdefault('missing_policy', '统一识别空白与明确NA标记；无、不适用及数值哨兵按字段约定处理，不自动删除。')
            return df
        except Exception as e:
            raise ValueError(f"文件读取失败: {str(e)}")
    
    def read_from_path(self, filepath):
        """
        从文件路径读取数据
        
        Parameters:
        -----------
        filepath : str
            文件路径
            
        Returns:
        --------
        pd.DataFrame
            读取的数据
        """
        if not os.path.exists(filepath):
            raise FileNotFoundError(f"文件不存在: {filepath}")
        
        filename = os.path.basename(filepath)
        with open(filepath, 'rb') as f:
            return self.read_file(f, filename)
