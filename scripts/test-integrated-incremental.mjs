import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {mkdtemp,mkdir,readFile,rm,stat,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join,dirname} from 'node:path';
import {spawnSync} from 'node:child_process';
import {fileURLToPath} from 'node:url';

const root=await mkdtemp(join(tmpdir(),'integrated-delta-'));
const script=fileURLToPath(new URL('./integrated-data.mjs',import.meta.url));
const hash=bytes=>createHash('sha256').update(bytes).digest('hex');
const descriptor=bytes=>({size:Buffer.byteLength(bytes),sha256:hash(bytes)});
async function put(name,bytes){const path=join(root,name);await mkdir(dirname(path),{recursive:true});await writeFile(path,bytes);}
const json=(name,value)=>put(name,JSON.stringify(value)+'\n');
function run(mode,option,ok=true){
  const r=spawnSync(process.execPath,[script,mode,root,...(option?[option]:[])],{encoding:'utf8'});
  if(ok)assert.equal(r.status,0,r.stderr);else assert.notEqual(r.status,0,r.stdout);
  return r.stdout;
}
async function version(code,map){
  const header={buildId:'build-'+code,datasetId:'data-'+code,versionCode:code,versionName:'1.0.'+code,sourceRegion:'jp'};
  const base='generated/jp/datasets/'+code,entries={};
  for(const [name,data] of Object.entries(map)){
    const path='jp/Local/'+code+'/'+name;await put(path,data);
    entries[name]={...descriptor(data),path,sourceKind:'local'};
  }
  const index=JSON.stringify({header,files:entries})+'\n';
  await put(base+'/indexes/assets.json',index);
  const manifest=JSON.stringify({artifacts:{'indexes/assets.json':descriptor(index)}})+'\n';
  await put(base+'/manifest.json',manifest);
  await json('metadata/jp/current.json',{...header,generatedPath:base,manifestSha256:hash(manifest)});
}
const target='jp/Integrated-data/';
try{
  await mkdir(join(root,'overrides/jp/music'),{recursive:true});
  await json('overrides/jp/music-sources.json',{files:{}});
  await version(1,{'Data/same.csv':'same','Data/changed.csv':'before','Data/gone.csv':'gone'});
  run('build');
  const old=await stat(join(root,target+'Data/same.csv'));
  await version(2,{'Data/same.csv':'same','Data/changed.csv':'after','Data/new.csv':'new'});
  const out=run('build','--incremental');
  assert.match(out,/"reused":1,"copied":2,"removed":1/);
  assert.equal((await stat(join(root,target+'Data/same.csv'))).ino,old.ino);
  assert.equal(await readFile(join(root,target+'Data/changed.csv'),'utf8'),'after');
  await assert.rejects(stat(join(root,target+'Data/gone.csv')),{code:'ENOENT'});
  assert.equal(await readFile(join(root,target+'Data/new.csv'),'utf8'),'new');
  const delta=await readFile(join(root,'metadata/jp/integrated.json'));
  run('verify');run('build');
  assert.deepEqual(await readFile(join(root,'metadata/jp/integrated.json')),delta);
  // The target and the otherwise-reused source independently reject tampering.
  await put('jp/Local/2/Data/same.csv','evil');
  run('build','--incremental',false);
  await rm(join(root,'.kbc-integrated'),{recursive:true,force:true});
  await put('jp/Local/2/Data/same.csv','same');
  await put(target+'Data/same.csv','evil');
  run('build','--incremental',false);
  await put(target+'Data/same.csv','same');
  run('verify');
  // File-to-directory changes fall back to the original complete staged build.
  await version(3,{'Data/same.csv/child':'child','Data/new.csv':'new'});
  assert.match(run('build','--incremental'),/"integratedBuildMode":"full"/);
  run('verify');
  await version(4,{'Data/same.csv':'file','Data/new.csv':'new'});
  assert.match(run('build','--incremental'),/"integratedBuildMode":"full"/);
  run('verify');
  // Exercise empty, exact-threshold and streaming-size assets.
  await version(5,{'Data/empty':'','Data/limit':'x'.repeat(1048576),'Data/large':'y'.repeat(1048577)});
  run('build','--incremental');
  run('verify');
  await put(target+'Data/empty','x');
  run('verify',undefined,false);
  await put(target+'Data/empty','');
  run('verify');
  console.log('Incremental build: exact ledger equivalence, unchanged inode, changed/added/removed files, corruption rejection and path transitions passed');
}finally{await rm(root,{recursive:true,force:true});}
