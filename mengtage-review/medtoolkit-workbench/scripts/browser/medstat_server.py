import os,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
import pandas as pd
import pyreadstat,xlwt
from workbench.medstat_ui import create_app
from werkzeug.serving import make_server
root=Path(sys.argv[1]);port=int(sys.argv[2])
df=pd.DataFrame({'group':[1.,1.,1.,2.,2.,2.], 'age':[20.,30.,40.,25.,35.,45.]})
df.to_csv(root/'sample.csv',index=False)
with pd.ExcelWriter(root/'sample.xlsx') as writer:
 pd.DataFrame({'skip':[999]}).to_excel(writer,sheet_name='说明',index=False)
 df.to_excel(writer,sheet_name='分析数据',index=False)
pyreadstat.write_sav(df,str(root/'sample.sav'),column_labels={'age':'年龄'},variable_value_labels={'group':{1:'A',2:'B'}},variable_measure={'group':'nominal','age':'scale'})
book=xlwt.Workbook();sheet=book.add_sheet('分析数据')
for c,name in enumerate(df.columns):sheet.write(0,c,name)
for r,row in enumerate(df.itertuples(index=False),1):
 for c,value in enumerate(row):sheet.write(r,c,value)
book.save(str(root/'sample.xls'))
app=create_app(root/'data',os.environ['WORKBENCH_ACCESS_TOKEN'])
with make_server('127.0.0.1',port,app) as server:
 print('ready',flush=True);server.serve_forever()
