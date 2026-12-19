// Compare the shipped single-file app with a fresh in-memory Vite build.
import {build} from 'vite';
import {readFile} from 'node:fs/promises';
import {strict as assert} from 'node:assert';
const result = await build({build:{write:false}, logLevel:'error'});
const asset = [result].flat().flatMap(bundle=>bundle.output).find(item=>item.fileName==='index.html');
assert(asset && asset.type==='asset','No single-file bundle was produced');
const shipped = await readFile(new URL('../dist/index.html',import.meta.url),'utf8');
const canonical = text=>text.replaceAll('\r\n','\n');
assert(canonical(shipped)===canonical(Buffer.from(asset.source).toString('utf8')),
       'Stale dist/index.html. Run npm --prefix ui run build.');
console.log('Release bundle matches a fresh build.');
