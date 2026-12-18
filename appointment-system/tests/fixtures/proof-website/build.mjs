/** Test-only: builds the neutral proof website (chunk 07, section 5.2) into a scratch folder, next to a throwaway
 * project installed from a test-sealed copy of this package. Nothing here is shipped to a client: it exists so the
 * page tests (`tests/*-native.test.mjs`, `tests/booking-experience-website.mjs`, `tests/enquiry-website-native.mjs`)
 * drive a real built website in Chrome without any client's website.
 *
 *   node tests/fixtures/proof-website/build.mjs --out <empty scratch folder> --layout single-form|stepped
 *        --setting one-provider|several-providers
 *
 * Reads BOOKING_BROWSER_NODE_MODULES (the pinned vite, React and peers) and BOOKING_PYTHON (the checks' Python 3.12).
 * Prints one JSON line naming BOOKING_WEBSITE_PROOF_PROJECT, BOOKING_WEBSITE_PROOF_SITE and BOOKING_PROOF_LAYOUT. */
import {spawnSync} from 'node:child_process';
import {cpSync,existsSync,mkdirSync,readdirSync,readFileSync,symlinkSync,writeFileSync} from 'node:fs';
import {dirname,resolve} from 'node:path';
import {createRequire} from 'node:module';
import {fileURLToPath,pathToFileURL} from 'node:url';

const here=dirname(fileURLToPath(import.meta.url)),master=resolve(here,'../../..');
export const LAYOUTS=Object.freeze(['single-form','stepped']);
export const SETTINGS=Object.freeze(['one-provider','several-providers']);
// The booking pages this website serves; each is a booking page by the package's own page prefix `/booking`.
export const BOOKING_PATHS=Object.freeze(['/booking','/booking/receipt','/booking/details','/booking/choose','/booking/mine']);
const PAGES={'/':{title:'Welcome',description:'Consultations by appointment, with clear fees and times.'},
 '/contact':{title:'Contact',description:'Send a question and we will reply by email.'},
 '/questions':{title:'Ask a question',description:'Ask a question before you book.'}};

function options(argv){
 const value=name=>{const index=argv.indexOf('--'+name);return index<0?undefined:argv[index+1];};
 const out=value('out'),layout=value('layout'),setting=value('setting');
 if(!out || !LAYOUTS.includes(layout) || !SETTINGS.includes(setting))
  throw Error('Use --out <empty folder> --layout '+LAYOUTS.join('|')+' --setting '+SETTINGS.join('|')+'.');
 return {out:resolve(out),layout,setting};
}

/** The throwaway project: a test-sealed whole copy installed through the package's own installer. */
const INSTALL=String.raw`
import json,shutil,subprocess,sys
from pathlib import Path
from tools.install.package import build,install,inventory
from tests.fixtures import installation
master,out,business=Path(sys.argv[1]),Path(sys.argv[2]),json.loads(sys.argv[3])
source=out/'sealed-copy'
for name in inventory(master):
    destination=source/name;destination.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(master/name,destination)
build(source,release='2.0.0-rc.1',test_copy=True)
project=out/'project';project.mkdir()
subprocess.run(['git','init','-q',str(project)],check=True)
settings=project/'appointment-settings';settings.mkdir()
facts=installation()
(settings/'project.json').write_text(json.dumps(facts))
(settings/'business-settings.json').write_text(json.dumps(business,ensure_ascii=False))
result=install(source,project,expected_root=project,installation_id=facts['installation_id'],project_id=facts['project_id'])
shutil.rmtree(source)
print(json.dumps({'status':result['status'],'release_digest':result['release_digest']}))
`;

export async function buildProofWebsite({out,layout,setting,python=process.env.BOOKING_PYTHON || 'python3',
 nodeModules=process.env.BOOKING_BROWSER_NODE_MODULES}){
 if(!nodeModules || !existsSync(resolve(nodeModules,'vite/package.json')))throw Error('BOOKING_BROWSER_NODE_MODULES must name the pinned packages.');
 if(existsSync(out) && readdirSync(out).length)throw Error('The scratch folder must be empty.');
 mkdirSync(out,{recursive:true});
 const chosen=JSON.parse(readFileSync(resolve(here,'settings',setting+'.json'),'utf8'));
 const installed=spawnSync(python,['-c',INSTALL,master,out,JSON.stringify(chosen.business)],{cwd:master,encoding:'utf8',
  env:{...process.env,PYTHONDONTWRITEBYTECODE:'1',PYTHONPATH:[master,resolve(master,'engine')].join(':')}});
 if(installed.status!==0)throw Error('The throwaway project could not be installed: '+installed.stderr.slice(-2000));
 const project=resolve(out,'project'),site=resolve(project,'website'),package_=resolve(project,'appointment-system');
 const facts=JSON.parse(readFileSync(resolve(project,'appointment-settings/project.json'),'utf8'));
 // The website's own copy of what it needs, as a receiving website keeps it beside its settings (no factory path).
 const forms=chosen.site.enquiry.forms;
 const channels=Object.fromEntries(forms.map(form=>[form.channel,{legacy_receipts:[]}]));
 const identity={installation_id:facts.installation_id,environment:facts.environment};
 const proofSite={layout,setting,brand:chosen.site.brand,surfaces:facts.surfaces,enquiry:chosen.site.enquiry,
  birth_details:chosen.business.site.birth_details===true,
  booking_profile:{version:1,...identity,legacy_callbacks:[],legacy_receipts:[],
   payment:{name:chosen.site.brand,description:'Appointment',color:'#2f5d62'}},
  enquiry_profile:{version:1,...identity,channels},...identity};
 writeFileSync(resolve(project,'appointment-settings/proof-site.json'),JSON.stringify(proofSite,null,1)+'\n');
 writeFileSync(resolve(project,'appointment-settings/booking-browser.json'),JSON.stringify(proofSite.booking_profile,null,1)+'\n');
 writeFileSync(resolve(project,'appointment-settings/enquiry-browser.json'),JSON.stringify(proofSite.enquiry_profile,null,1)+'\n');
 cpSync(resolve(here,'site'),site,{recursive:true});
 symlinkSync(resolve(nodeModules),resolve(site,'node_modules'),'dir');
 const require=createRequire(resolve(nodeModules,'proof-website.cjs'));
 const {build}=await import(pathToFileURL(require.resolve('vite')).href);
 const {surfaceManifestPlugin,writeSurfaceManifest}=await import(pathToFileURL(resolve(package_,'tools/build/surfaces.mjs')).href);
 const {generateModes}=await import(pathToFileURL(resolve(package_,'tools/build/page-modes.mjs')).href);
 // Every booking page module is its own lazy chunk; general code never imports one (surfaces.mjs checks the bundle).
 const bookingModules=['src/booking-form.mjs','src/receipt-page.mjs','src/details-page.mjs','src/panel-page.mjs','src/my-booking-page.mjs'];
 await build({root:site,configFile:false,logLevel:'error',base:'/',publicDir:resolve(site,'public'),
  define:{'process.env.NODE_ENV':'"production"'},
  build:{outDir:'dist',emptyOutDir:true,sourcemap:false,assetsInlineLimit:0,reportCompressedSize:false,
   rollupOptions:{input:resolve(site,'index.html')}},
  plugins:[surfaceManifestPlugin({bookingModules})]});
 const dist=resolve(site,'dist'),publicPaths=[...new Set(['/','/contact',...forms.map(form=>form.path)])];
 const manifest=writeSurfaceManifest({dist,publicDirectory:resolve(site,'public'),project:facts,publicPaths,
  bookingPaths:[...BOOKING_PATHS],backendPaths:[],publicAssets:{'/mark.svg':'general'}});
 const shell=readFileSync(resolve(dist,'index.html'),'utf8');
 generateModes({dist,shell,project:facts,manifest,brand:chosen.site.brand,
  pages:Object.fromEntries(publicPaths.map(path=>[path,[PAGES[path].title,PAGES[path].description]])),
  offDescriptions:{'/':'Consultations by appointment. Send a question to arrange a time.'}});
 return {BOOKING_WEBSITE_PROOF_PROJECT:project,BOOKING_WEBSITE_PROOF_SITE:site,BOOKING_PROOF_LAYOUT:layout,
  BOOKING_PROOF_SETTING:setting,release_digest:JSON.parse(installed.stdout.trim().split('\n').at(-1)).release_digest};
}

if(process.argv[1] && import.meta.url===pathToFileURL(resolve(process.argv[1])).href){
 console.log(JSON.stringify(await buildProofWebsite(options(process.argv.slice(2)))));
}
