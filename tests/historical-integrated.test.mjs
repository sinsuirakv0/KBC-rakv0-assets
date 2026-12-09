import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {mkdir,mkdtemp,readFile,rm,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {test} from 'node:test';
import {hashFile,readJson,writeJson} from '../scripts/lib/data-files.mjs';

const script=name=>fileURLToPath(new URL('../scripts/'+name,import.meta.url));

test('historical integration adds verified bytes and isolates the full and delta archives',async()=>{
  const root=await mkdtemp(path.join(tmpdir(),'historical-integrated-'));
  try{
    const at=name=>path.join(root,name);
    const run=(mode,...args)=>execFileSync(process.execPath,[script('integrated-data.mjs'),mode,root,...args],{stdio:'pipe'});
    const pack=(out,...args)=>{
      const python=process.platform==='win32'?['py','-3']:['python3'];
      execFileSync(python[0],[...python.slice(1),script('package-integrated.py'),root,at(out),
        'fixture','test/assets',out,...args],{stdio:'pipe'});
      return readJson(at(out+'/manifest.json'));
    };
    async function asset(file,text,sourceKind){
      await mkdir(path.dirname(at(file)),{recursive:true});
      await writeFile(at(file),text);
      return {path:file,sourceKind,...await hashFile(at(file))};
    }
    const activeName='Data/active.csv',pastName='Data/retired.csv';
    const active=await asset('jp/Local/1600000/DataLocal/active.csv','current','local');
    const past=await asset('overrides/jp/historical/'+pastName,'retired','historical');
    const source={versionName:'15.7.0',versionCode:1507000,datasetId:'archive',
      apkSource:'https://example.com/jp/',apkPath:'assets/DataLocal.pack',sourcePack:'DataLocal',
      permission:'Test fixture',sha256:past.sha256,size:past.size};
    const generatedPath='generated/jp/datasets/1600000';
    async function generate(buildId,historical){
      const header={datasetId:'fixture',buildId,versionCode:1600000,versionName:'16.0.0',sourceRegion:'jp'};
      const indexes={'indexes/assets.json':{header,files:{[activeName]:active}}};
      if(historical)indexes['indexes/historical.json']={header,files:{[pastName]:past},sources:{[pastName]:source}};
      const artifacts={};
      for(const [name,index] of Object.entries(indexes)){
        const file=at(generatedPath+'/'+name);
        await writeJson(file,index);
        artifacts[name]=await hashFile(file);
      }
      const manifest=at(generatedPath+'/manifest.json');
      await writeJson(manifest,{header,artifacts});
      await writeJson(at('metadata/jp/current.json'),{...header,generatedPath,manifestSha256:(await hashFile(manifest)).sha256});
    }
    await mkdir(at('overrides/jp/music'),{recursive:true});
    await writeJson(at('overrides/jp/music-sources.json'),{files:{}});
    await generate('old',false);
    run('build');
    await pack('old-release');
    const ledger='metadata/jp/integrated.json', before=await readJson(at(ledger));
    await writeJson(at('old.json'),before);

    await generate('with-history',true);
    run('build','--additions-only');
    run('verify');
    const after=await readJson(at(ledger));
    assert.deepEqual(after.files[activeName],before.files[activeName]);
    assert.deepEqual(after.files[pastName].provenance,source);
    assert.equal(after.header.versionCode,before.header.versionCode);
    run('build','--additions-only');
    assert.deepEqual(await readJson(at(ledger)),after);
    run('build');
    assert.deepEqual(await readJson(at(ledger)),after);

    const release=await pack('release','--base',at('old-release/manifest.json'),at('old.json'));
    assert.equal(release.archives.Data.fileCount,1);
    assert.equal(release.delta.addedCount+release.delta.changedCount+release.delta.removedPaths.length,0);
    assert.equal(release.historical.archives.Data.fileCount,1);
    assert.equal(release.historical.delta.addedCount,1);
    assert.deepEqual(await readFile(at('release/Data.zip')),await readFile(at('old-release/Data.zip')));
    assert.deepEqual(Object.keys((await readJson(at('release/historical-index.json'))).files),[pastName]);

    const file=at('jp/Integrated-data/'+activeName);
    await writeFile(file,'changed');
    assert.throws(()=>run('build','--additions-only'),/would change or remove/);
    assert.equal(await readFile(file,'utf8'),'changed');
  }finally{await rm(root,{recursive:true,force:true});}
});
