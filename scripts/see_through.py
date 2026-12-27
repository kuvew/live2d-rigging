"""Offline two-stage runner for the installed, reviewed See-through v0.0.2 on Windows.
Use the tool's own virtual environment in fresh processes. Never call a prior character's hardcoded runner.
"""
import argparse, hashlib, json, os, struct, subprocess, sys
from pathlib import Path

LAMA = "11d30fbb3000fb2eceae318b75d9ced9229d99ae990a7f8b3ac35c8d31f2c935"
def sha(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest() if hasattr(hashlib,"file_digest") else hashlib.sha256(f.read()).hexdigest()
def check(test, msg):
    if not test:
        raise SystemExit(msg)
def cli():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tool',type=Path,required=True,help="Installed local See-through root, containing .venv, repo, models and torch-cache")
    parser.add_argument('--source',type=Path,required=True,help="Square PNG of one character")
    parser.add_argument('--out',type=Path,required=True,help="Fresh directory outside the installation")
    parser.add_argument('--seed',type=int,default=42)
    parser.add_argument('--resume',action='store_true',help='Resume the exact same source, settings and directory')
    parser.add_argument('--check',action='store_true',help='Read-only preflight')
    memory=parser.add_mutually_exclusive_group()
    memory.add_argument('--group-offload',action='store_true',help='Use See-through group offload if supported')
    memory.add_argument('--separate-groups',action='store_true',help='Reload the v3 UNet between body and face to release VRAM before decoding')
    a=parser.parse_args()
    tool=a.tool.resolve(strict=True)
    src=a.source.resolve(strict=True)
    out=a.out.resolve()
    check(not out.is_relative_to(tool) and not src.is_relative_to(out),'Use a separate output directory')
    with src.open('rb') as f: header=f.read(24)
    check(header[:8]==b'\x89PNG\r\n\x1a\n' and header[12:16]==b'IHDR' and src.suffix.lower()=='.png','Expected a PNG')
    width,height=struct.unpack('>II',header[16:])
    check(width==height and width>0,'Supply a square single-character master first. Preserve its coordinate transform.')
    exe=tool/'.venv/Scripts/python.exe'
    repo=tool/'repo'
    layer=tool/'models/seethroughv0.0.2_layerdiff3d'
    depth=tool/'models/seethroughv0.0.1_marigold'
    weight=tool/'torch-cache/hub/checkpoints/lama_large_512px.ckpt'
    code=repo/'common/utils/inference_utils.py'
    annotator=repo/'annotators/lama_inpainter/__init__.py'
    for f in (exe,code,annotator,weight,layer/'model_index.json',depth/'model_index.json'):
        check(f.is_file(),'Missing local dependency '+str(f))
    for d in (layer,depth):
        check(any(d.rglob('*.safetensors')), 'Missing weights '+str(d))
    check(sha(weight)==LAMA and 'weights_only=True' in annotator.read_text('utf-8').replace(' ',''),'Verify the local LaMa checkpoint and weights_only loader')
    key=dict(input=src.name,sha256=sha(src),size=[width,height],seed=a.seed,group_offload=a.group_offload,
             separate_groups=a.separate_groups,
             inference_sha256=sha(code),layers=layer.name,depth=depth.name,resolution=1280,resolution_depth=768)
    print(json.dumps(key,ensure_ascii=True),flush=True)
    if a.resume:
        check((out/'source.json').is_file() and json.loads((out/'source.json').read_text('utf-8'))==key,'Mismatched resume record')
    else:
        check(not out.exists(),'Output exists. Choose a new folder or use --resume for the same run.')
    if a.check: return
    if not a.resume:
        out.mkdir(parents=True)
        (out/'source.json').write_text(json.dumps(key,indent=2,ensure_ascii=False),'utf-8')
    env=dict(os.environ,HF_HOME=str(tool/'hf-cache'),TORCH_HOME=str(tool/'torch-cache'),HF_HUB_OFFLINE='1',
             HF_HUB_DISABLE_TELEMETRY='1',TRANSFORMERS_OFFLINE='1',PYTHONUNBUFFERED='1',PYTHONUTF8='1',
             PYTHONDONTWRITEBYTECODE='1',OPENBLAS_NUM_THREADS='8',MKL_NUM_THREADS='8',OMP_NUM_THREADS='8')
    # Leave MIOpen on its normal device cache. A redirected folder may lack its required filesystem lock semantics.
    for k in ['TORCHINDUCTOR_CACHE_DIR','TRITON_CACHE_DIR']:
        tmp=out/'cache'/k
        tmp.mkdir(parents=True,exist_ok=True)
        env[k]=str(tmp)
    for stage in (('trunk','layers','depth') if a.separate_groups else ('layers','depth')):
        marker=out/(stage+'.done')
        if marker.exists():
            check(all((out/k).is_file() and sha(out/k)==v for k,v in json.loads(marker.read_text()).items()),'File changed after '+stage)
            continue
        print('Running',stage,flush=True)
        args=[str(exe),'-B','-u',str(Path(__file__).resolve()),'--worker',stage,str(src),str(out),str(layer),str(depth),str(a.seed),str(int(a.group_offload))]
        if a.separate_groups: args.append('separate')
        log=out/(stage+'.log')
        with log.open('ab') as f:
            result=subprocess.run(args,cwd=repo,stdout=f,stderr=subprocess.STDOUT,env=env)
        files=[out/src.stem/(k+'.png') for k in ('src_img','front hair','back hair','face','eyelash','eyebrow','irides','mouth')] if stage=='layers' else [out/(src.stem+k) for k in ('.psd','.psd.json','_depth.psd')]
        if stage=='trunk':
            files=[out/src.stem/(k+'.png') for k in TRUNK+['src_img','src_head']]
        check(result.returncode==0 and all(f.is_file() and f.stat().st_size for f in files),'Stage failed. Inspect '+str(log)+' code '+str(result.returncode))
        if stage=='layers':
            files=sorted((out/src.stem).glob('*.png'))
        marker.write_text(json.dumps({f.relative_to(out).as_posix():sha(f) for f in files},indent=2))
    parts=json.loads((out/(src.stem+'.psd.json')).read_text('utf-8'))['parts']
    print('Finished',len(parts),'PSD parts:',', '.join(parts))
TRUNK=['front hair','back hair','head','neck','neckwear','topwear','handwear','bottomwear','legwear','footwear','tail','wings','objects']
class BodySaved(Exception):
    pass
def isolate(stage, folder):
    import gc, torch, numpy as np
    from modules.layerdiffuse.layerdiff3d import UNetFrameConditionModel as UNet
    from accelerate import init_empty_weights
    from safetensors import safe_open
    def stream(cls,path,subfolder,torch_dtype):
        directory=Path(path)/subfolder
        file=directory/'diffusion_pytorch_model.safetensors'
        check(torch_dtype==torch.bfloat16,'Requires BF16')
        with init_empty_weights():
            model=cls.from_config(cls.load_config(str(directory)))
        with file.open('rb') as reader:
            n=int.from_bytes(reader.read(8),'little')
            check(0<n<=100000000,'Invalid header')
            header=json.loads(reader.read(n))
            header.pop('__metadata__',None)
            with safe_open(file,framework='numpy') as meta:
                check(set(meta.keys())==set(header)==set(model.state_dict()),'UNet state mismatch')
                for name,v in header.items():
                    desc=meta.get_slice(name)
                    check(v['shape']==desc.get_shape() and desc.get_dtype()=='BF16','Tensor mismatch')
                    del desc
            del meta
            gc.collect()
            print('Validated local UNet',len(header),flush=True)
        # The v3 loader asks for device and dtype during VAE encoding.
        # Keep only a marker parameter on the GPU until the first denoising step.
        model.register_parameter('_pending_device',torch.nn.Parameter(torch.empty(1,device='cuda',dtype=torch_dtype),requires_grad=False))
        model.to=lambda *a,**kw:model
        def materialize(net,args):
            start.remove()
            del net.to
            del net._pending_device
            torch.cuda.synchronize()
            gc.collect()
            torch.cuda.empty_cache()
            print('Encoder done, loading UNet',flush=True)
            weights={}
            with file.open('rb') as reader:
                reader.seek(8+n)
                load_blocks(weights,reader)
            net.load_state_dict(weights,strict=True,assign=True)
            del weights
            net.to('cuda',dtype=torch_dtype)
            print('UNet ready',flush=True)
        def load_blocks(weights,reader):
            for name,v in sorted(header.items(),key=lambda t:t[1]['data_offsets'][0]):
                a,b=v['data_offsets']
                check(a==reader.tell()-n-8 and a<=b<=file.stat().st_size-n-8,'Tensor mismatch')
                block=bytearray(b-a)
                check(reader.readinto(block)==b-a,'Incomplete tensor read')
                weights[name]=torch.frombuffer(block,dtype=torch_dtype).reshape(v['shape']).to('cuda')
                del block
                if len(weights)%500==0:print('Loaded',len(weights),b,flush=True)
        start=model.register_forward_pre_hook(materialize)
        return model.eval()
    UNet.from_pretrained=classmethod(stream)
    from types import SimpleNamespace
    from PIL import Image
    from modules.layerdiffuse.diffusers_kdiffusion_sdxl import KDiffusionStableDiffusionXLPipeline as Pipeline
    call=Pipeline.__call__
    def run(pipe,*a,**kw):
        idx=kw.get('group_index')
        check(idx in (0,1),'Expected See-through v3 groups')
        if idx==1 and stage=='trunk':
            raise BodySaved
        if idx==0 and stage=='layers':
            check(kw['prompt']==TRUNK,'Unexpected body layer order')
            # The local v3 pipeline draws a single shared (1,1,4,H/8,W/8) noise tensor.
            # Advance the per-image RNG exactly once even when reusing the first group.
            torch.randn((1,1,4,160,160),generator=kw['generator'],device=pipe.unet.device,dtype=pipe.unet.dtype)
            cached=[np.array(Image.open(folder/(k+'.png'))) for k in TRUNK]
            check(all(ar.shape==(1280,1280,4) for ar in cached),'Incompatible body checkpoint')
            return SimpleNamespace(images=cached)
        decoded=0
        def before_decode(layer,inputs):
            nonlocal decoded
            if decoded==0:
                torch.cuda.synchronize()
                pipe.unet.to('meta')
                gc.collect()
                torch.cuda.empty_cache()
            decoded+=1
            print('Decode',kw['prompt'][decoded-1],flush=True)
        hook=pipe.trans_vae.decoder.register_forward_pre_hook(before_decode)
        try:
            return call(pipe,*a,**kw)
        finally:
            hook.remove()
    Pipeline.__call__=run
def worker(stage,src,out,layer,depth,seed,offload,mode=''):
    import faulthandler
    faulthandler.enable()
    # Run against the same source tree as preflight, even without an editable install.
    repo=Path.cwd()
    sys.path[:0]=[str(repo/'common'),str(repo)]
    from importlib.util import find_spec
    spec=find_spec('utils.inference_utils')
    check(spec and spec.origin and Path(spec.origin).resolve()==(repo/'common/utils/inference_utils.py').resolve(),
          'See-through utils import does not match the checked source tree')
    from utils.inference_utils import apply_layerdiff,apply_marigold,further_extr
    from utils.torch_utils import seed_everything
    import torch

    check(torch.cuda.is_available(),'No GPU runtime in the selected environment')
    print(torch.__version__,torch.cuda.get_device_name(0),flush=True)
    seed_everything(int(seed))
    opts=dict(seed=int(seed),save_dir=out,group_offload=bool(int(offload)))
    if stage in ('trunk','layers'):
        if mode=='separate': isolate(stage,Path(out)/Path(src).stem)
        try:
            apply_layerdiff(src,layer,resolution=1280,num_inference_steps=30,**opts)
        except BodySaved:
            check(stage=='trunk','Body checkpoint not requested')
    elif stage=='depth':
        apply_marigold(src,depth,resolution=768,**opts)
        further_extr(str(Path(out)/Path(src).stem),rotate=False,save_to_psd=True,tblr_split=False)
    print('Finished',stage,flush=True)
if __name__=='__main__':
    if sys.argv[1:2]==['--worker']: worker(*sys.argv[2:])
    else: cli()
