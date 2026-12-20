import {constants,closeSync,fstatSync,openSync,readSync} from 'node:fs';
import {createHash} from 'node:crypto';
import {copyFile,mkdir,rename,rm} from 'node:fs/promises';
import path from 'node:path';
import {files,hashFile,parallel,readJson,within,writeJson} from './lib/data-files.mjs';

// Most assets are small. A bounded read avoids creating tens of thousands of
// streams while still comparing the actual byte count and full SHA-256 digest.
// Large files retain the original streaming path.
async function hashEntry(file,expectedSize){
  if(process.env.KBC_INTEGRATED_STREAM_HASH==='1'||!Number.isSafeInteger(expectedSize)||expectedSize<0||expectedSize>1048576)
    return hashFile(file);
  const fd=openSync(file,'r');
  try{
    const info=fstatSync(fd);
    if(!info.isFile())throw Error('Nonregular asset: '+file);
    if(info.size!==expectedSize)return {size:info.size,sha256:''};
    const bytes=Buffer.allocUnsafe(expectedSize);
    let offset=0;
    while(offset<expectedSize){
      const count=readSync(fd,bytes,offset,expectedSize-offset,null);
      if(!count)return {size:offset,sha256:''};
      offset+=count;
    }
    if(readSync(fd,Buffer.allocUnsafe(1),0,1,null))return {size:offset+1,sha256:''};
    return {size:offset,sha256:createHash('sha256').update(bytes).digest('hex')};
  }finally{closeSync(fd);}
}

const [mode,argument,option]=process.argv.slice(2),root=path.resolve(argument);
const additionsOnly=option==='--additions-only',incremental=option==='--incremental';
if(!['build','verify'].includes(mode)||(option&&(mode!=='build'||(!additionsOnly&&!incremental))))
  throw Error('Usage: integrated-data.mjs build|verify <assets> [--additions-only|--incremental]');
const current=await readJson(within(root,'metadata/jp/current.json'));
const generated=within(root,current.generatedPath);
const manifest=await readJson(within(generated,'manifest.json'));
if((await hashFile(within(generated,'manifest.json'))).sha256!==current.manifestSha256)throw Error('Unverified generated manifest');
async function readIndex(name){
  const descriptor=manifest.artifacts[name],file=within(generated,name),actual=await hashFile(file);
  if(actual.sha256!==descriptor.sha256||actual.size!==descriptor.size)throw Error('Asset index mismatch: '+name);
  const index=await readJson(file);
  if(['buildId','datasetId','versionCode','versionName','sourceRegion'].some(key=>index.header[key]!==current[key]))
    throw Error('Mixed integrated dataset: '+name);
  return index;
}
const index=await readIndex('indexes/assets.json');
const selected=new Map(Object.entries(index.files));
const sources=new Map();
if(manifest.artifacts['indexes/historical.json']){
  const historical=await readIndex('indexes/historical.json');
  for(const [name,entry] of Object.entries(historical.files)){
    const source=historical.sources[name];
    if(selected.has(name)||entry.sourceKind!=='historical'||entry.path!=='overrides/jp/historical/'+name||
      source?.sha256!==entry.sha256||source.size!==entry.size||!source.permission)throw Error('Invalid historical asset: '+name);
    selected.set(name,entry);
    sources.set(name,source);
  }
}
const entries=[...selected].sort(([a],[b])=>a<b?-1:a>b?1:0);
for(const [name] of entries){
  if(name.includes('\\')||name.split('/').some(part=>!part||part==='.'||part==='..'))throw Error('Invalid integrated path: '+name);
}
const target=within(root,'jp/Integrated-data');
const metadata=within(root,'metadata/jp/integrated.json');
if(mode==='build'){
  const music=await readJson(within(root,'overrides/jp/music-sources.json'));
  const baseline=within(root,'overrides/jp/music');
  if((await files(baseline)).join('\n')!==Object.keys(music.files).sort().join('\n'))throw Error('Music baseline inventory differs');
  await parallel(Object.entries(music.files),async([name,expected])=>{
    const actual=await hashEntry(within(baseline,name),expected.size);
    if(actual.size!==expected.size||actual.sha256!==expected.sha256)throw Error('Music baseline changed: '+name);
  });
  let stage=target, additions=entries, removed=[], reused=[];
  let reuseExisting=false;
  if(additionsOnly){
    const before=await readJson(metadata);
    if(['versionCode','versionName','datasetId'].some(key=>before.header[key]!==current[key]))
      throw Error('Historical restoration changed current APK identity');
    if((await files(target)).join('\n')!==Object.keys(before.files).sort().join('\n'))
      throw Error('Historical restoration requires a complete integrated baseline');
    await parallel(Object.entries(before.files),async([name,entry])=>{
      const after=selected.get(name),actual=await hashEntry(within(target,name),entry.size);
      if(after?.sha256!==entry.sha256||after.size!==entry.size||actual.sha256!==entry.sha256||actual.size!==entry.size)
        throw Error('Historical restoration would change or remove: '+name);
    });
    additions=entries.filter(([name])=>!Object.hasOwn(before.files,name));
    if(additions.some(([name])=>!sources.has(name)))throw Error('Addition without historical provenance');
    await parallel(additions,async([name,file])=>{
      const actual=await hashEntry(within(root,file.path),file.size);
      if(actual.size!==file.size||actual.sha256!==file.sha256)throw Error('Historical source differs: '+name);
    });
  }else{
    stage=within(root,'.kbc-integrated');await mkdir(stage);
    if(incremental){
      // The inventory describes an earlier verified checkout. Only retain files
      // whose bytes still match the new selected inventory; source paths can change.
      const before=await readJson(metadata);
      if(before.schemaVersion!==1||before.path!=='jp/Integrated-data'||!before.files||Array.isArray(before.files))
        throw Error('Invalid incremental baseline');
      const oldNames=Object.keys(before.files).sort(),oldSet=new Set(oldNames),oldDirs=new Set();
      if((await files(target)).join('\n')!==oldNames.join('\n'))throw Error('Incomplete incremental baseline');
      for(const name of oldNames){
        within(target,name);
        let dir=path.posix.dirname(name);
        while(dir!=='.'){oldDirs.add(dir);dir=path.posix.dirname(dir);}
      }
      // A file/directory transition needs the original full, staged rebuild.
      const conflicts=entries.some(([name])=>{
        if(oldDirs.has(name))return true;
        let dir=path.posix.dirname(name);
        while(dir!=='.'){if(oldSet.has(dir))return true;dir=path.posix.dirname(dir);}
        return false;
      });
      if(!conflicts){
        reuseExisting=true;
        removed=oldNames.filter(name=>!selected.has(name));
        for(const [name,file] of entries){
          const old=Object.hasOwn(before.files,name)&&before.files[name];
          if(old&&old.size===file.size&&old.sha256===file.sha256)reused.push([name,file]);
        }
        const reusedNames=new Set(reused.map(([name])=>name));
        additions=entries.filter(([name])=>!reusedNames.has(name));
        // Independently verify the new source, even when the integrated file's
        // contents are identical. The final inventory walk also verifies all targets.
        await parallel(reused,async([name,file])=>{
          const actual=await hashEntry(within(root,file.path),file.size);
          if(actual.size!==file.size||actual.sha256!==file.sha256)throw Error('Reused source differs: '+name);
        });
      }
    }
  }
  await parallel(additions,async([name,file])=>{
    const destination=within(stage,name);await mkdir(path.dirname(destination),{recursive:true});
    await copyFile(within(root,file.path),destination,constants.COPYFILE_EXCL);
    const actual=await hashEntry(destination,file.size);
    if(actual.size!==file.size||actual.sha256!==file.sha256)throw Error('Integrated copy differs: '+name);
  });
  // 公開前の候補checkout内でだけ置換する。外部への確定はGitの1コミット。
  if(reuseExisting){
    // Changed bytes have passed their digest checks before touching the target.
    // This worktree is private to the job; publication remains a single Git commit.
    for(const name of removed)await rm(within(target,name));
    await parallel(additions,async([name])=>{
      const destination=within(target,name);await mkdir(path.dirname(destination),{recursive:true});
      await rename(within(stage,name),destination);
    });
    await rm(stage,{recursive:true,force:true});
  }else if(!additionsOnly){await rm(target,{recursive:true,force:true});await rename(stage,target);}
  console.log(JSON.stringify({integratedBuildMode:reuseExisting?'incremental':additionsOnly?'additions-only':'full',
    reused:reused.length,copied:additions.length,removed:removed.length}));
  await writeJson(metadata,{schemaVersion:1,path:'jp/Integrated-data',header:index.header,files:Object.fromEntries(entries.map(([name,file])=>[name,
    {size:file.size,sha256:file.sha256,sourcePath:file.path,sourceKind:file.sourceKind,...(sources.has(name)?{provenance:sources.get(name)}:{})}]))});
}
const integrated=await readJson(metadata);
if(integrated.header.buildId!==current.buildId||integrated.header.datasetId!==current.datasetId)throw Error('Integrated/current mismatch');
if(Object.keys(integrated.files).length!==selected.size)throw Error('Integrated ledger count differs');
if((await files(target)).join('\n')!==entries.map(([name])=>name).join('\n'))throw Error('Unexpected or missing integrated files');
await parallel(entries,async([name,file])=>{
  const actual=await hashEntry(within(target,name),file.size),entry=integrated.files[name];
  if(!entry||entry.sourcePath!==file.path||entry.sourceKind!==file.sourceKind||
    actual.size!==file.size||actual.sha256!==file.sha256||entry.size!==file.size||entry.sha256!==file.sha256||
    JSON.stringify(entry.provenance)!==JSON.stringify(sources.get(name)))throw Error('Integrated integrity mismatch: '+name);
});
console.log(JSON.stringify({integratedVerified:true,versionCode:current.versionCode,buildId:current.buildId,files:selected.size,
  historicalFiles:sources.size,musicFiles:entries.filter(([name])=>name.startsWith('music/')).length,
  folders:[...new Set(entries.map(([name])=>name.split('/')[0]))]}));

