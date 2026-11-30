"""Start the local-only workbench; blank model settings for this release."""
import argparse,os,secrets,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from workbench.core import Store
from workbench.server import serve

def main():
    parser=argparse.ArgumentParser(description='Start MedToolkit local desktop workbench')
    parser.add_argument('--port',type=int,default=8765)
    parser.add_argument('--data',type=Path,default=ROOT/'runtime')
    parser.add_argument('--disable-llm',action='store_true',help='Blank out external LLM API keys and use local deterministic engines only')
    parser.add_argument('--ui', choices=['medstat','workbench'], default='medstat', help='Default: original MedStat frontend; workbench remains available on the next port')
    args=parser.parse_args()
    if not 1<=args.port<=65535:parser.error('port must be 1..65535')
    token=os.environ.get('WORKBENCH_ACCESS_TOKEN','')
    if token and len(token)<32:parser.error('WORKBENCH_ACCESS_TOKEN must contain at least 32 characters')
    if not token:
        token=secrets.token_urlsafe(32);os.environ['WORKBENCH_ACCESS_TOKEN']=token
        print('本次访问令牌（仅在本机浏览器输入，不分享终端截图）：'+token,flush=True)
    else:print('使用环境变量中的工作台访问令牌。',flush=True)
    if args.disable_llm:
        os.environ['GEMINI_API_KEY']='';os.environ['GEMINI_MODEL']='';os.environ['OPENAI_API_KEY']=''
    else:
        os.environ.setdefault('GEMINI_API_KEY','');os.environ.setdefault('GEMINI_MODEL','')
    if args.ui=='workbench':print(f'工作台 http://127.0.0.1:{args.port}/  |  写作 /writer  |  来源 /sources  |  筛选 /screening',flush=True)
    print('数据目录：'+str(args.data.resolve()),flush=True)
    if args.ui == 'workbench':
        serve(Store(args.data),args.port)
    else:
        if args.port == 65535:parser.error('MedStat mode requires port <=65534')
        import threading
        from workbench.medstat_ui import create_app
        from werkzeug.serving import make_server
        app=create_app(args.data/'medstat',token)
        app.config['WORKBENCH_URL']=f'http://127.0.0.1:{args.port+1}/'
        # Keep the existing research workbench available beside MedStat.
        with make_server('127.0.0.1',args.port,app,threaded=True) as httpd:
            ready=threading.Event()
            worker=threading.Thread(target=serve,args=(Store(args.data),args.port+1,ready),daemon=True)
            worker.start()
            if not ready.wait(5):raise SystemExit('研究工作台未能启动，请检查相邻端口或终端错误。')
            print(f'MedStat原版统计界面：http://127.0.0.1:{args.port}/；研究工作台：http://127.0.0.1:{args.port+1}/',flush=True)
            httpd.serve_forever()

if __name__=='__main__':main()
