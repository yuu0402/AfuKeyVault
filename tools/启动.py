"""只为本次命令创建独立客户端配置，不读写原有登录。"""
import getpass,os,shutil,sys,subprocess,tempfile
from pathlib import Path

def launch(client,port,model=None):
    if client not in ('claude','codex') or not port.isascii() or not port.isdecimal() or not 0<int(port)<65536:
        raise SystemExit('请选择 claude 或 codex，并给出本机网关的模型端口。')
    exe=shutil.which(client)
    if not exe: raise SystemExit('找不到客户端。')
    if not sys.stdin.isatty(): raise SystemExit('请在交互终端输入工具钥匙。')
    origin='http://127.0.0.1:'+str(int(port))
    key=getpass.getpass('网关工具钥匙（不是厂商钥匙）：')
    if not key.strip(): raise SystemExit('缺少工具钥匙。')
    with tempfile.TemporaryDirectory(prefix='gw-client-',dir='/private/tmp') as home:
        env={k:os.environ[k] for k in ('PATH','TERM','LANG','COLORTERM','LC_ALL','SHELL','USER') if k in os.environ}
        env.update(HOME=home,CLAUDE_CONFIG_DIR=home+'/cc',CODEX_HOME=home+'/codex',DISABLE_TELEMETRY='1',CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC='1'); Path(env['CODEX_HOME']).mkdir(mode=0o700)
        if client=='claude':
            model=model or 'pplx/anthropic/claude-sonnet-5-6'
            env.update(ANTHROPIC_API_KEY=key,ANTHROPIC_BASE_URL=origin,ANTHROPIC_DEFAULT_HAIKU_MODEL=model,CLAUDE_CODE_MAX_OUTPUT_TOKENS='4096')
            args=['--model',model,'--tools','Read,Write,Edit,Bash,Glob,Grep,TaskCreate,TaskList,TaskUpdate']
        else:
            env['GATE_KEY']=key
            args=['-m',model or 'gpt-6.3-astra','-c','model_provider="gate"','-c',f'model_providers.gate={{name="gate",base_url="{origin}/v1",env_key="GATE_KEY",wire_api="responses",supports_websockets=false}}','-c','web_search="disabled"']
        return subprocess.run([exe,*args],env=env).returncode
if __name__=='__main__':
    if len(sys.argv) not in (3,4): raise SystemExit('启动.py claude|codex 端口 [模型名]')
    sys.exit(launch(*sys.argv[1:]))
