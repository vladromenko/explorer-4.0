"""Exercise the real native pointer widget without importing or opening hardware."""
import ast
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.request


def serve_widget():
    from nicegui import app, ui
    source=Path(__file__).resolve().parents[1]/'explorer4/app.py'
    function=next(n for n in ast.parse(source.read_text()).body
                  if isinstance(n,ast.FunctionDef) and n.name=='tank_drive_pad')
    namespace={'ui':ui,'json':json}
    exec(compile(ast.Module(body=[function],type_ignores=[]),str(source),'exec'),namespace)
    observed=[]
    @app.get('/events')
    def events():return observed
    @ui.page('/')
    def page():
        namespace['tank_drive_pad'](lambda e:observed.append(e.args),lambda:observed.append({'stop':True}))
    ui.run(host='127.0.0.1',port=int(os.environ['TANK_POINTER_TEST_PORT']),reload=False,show=False)


def check_widget(base):
    import pytest
    module=os.environ.get('TANK_POINTER_PLAYWRIGHT_JS')
    if not module:pytest.skip('Set TANK_POINTER_PLAYWRIGHT_JS to the installed Playwright JS module')
    script=r"""
import assert from 'node:assert/strict';
import {pathToFileURL} from 'node:url';
const {chromium}=await import(pathToFileURL(process.env.TANK_POINTER_PLAYWRIGHT_JS));
const browser=await chromium.launch({headless:true,args:['--no-sandbox']});
try {
 const page=await browser.newPage(),errors=[];
 page.on('pageerror',e=>errors.push(String(e)));
 await page.goto(process.env.TANK_POINTER_TEST_URL);
 const pad=page.locator('#tank-drive-pad');await pad.waitFor({state:'visible'});
 const button=pad.getByRole('button',{name:'Поворот влево',exact:true});
 await button.hover();await page.mouse.down();await page.waitForTimeout(100);
 await page.mouse.move(500,500);await page.mouse.up();await page.waitForTimeout(100);
 let rows=await (await page.request.get(process.env.TANK_POINTER_TEST_URL+'/events')).json();
 assert.equal(rows[0].key,'left');assert.equal(rows[0].pressed,true);
 assert(rows[0].source.startsWith('pointer:'));
 assert(rows.some(r=>r.pressed===false&&r.source===rows[0].source));
 for(const event of ['pointercancel','lostpointercapture']) {
  await button.dispatchEvent(event,{pointerId:41});await page.waitForTimeout(50);
 }
 rows=await (await page.request.get(process.env.TANK_POINTER_TEST_URL+'/events')).json();
 assert.equal(rows.filter(r=>r.source==='pointer:41'&&r.pressed===false).length,2);
 await pad.getByRole('button',{name:'STOP',exact:true}).click();await page.waitForTimeout(50);
 rows=await (await page.request.get(process.env.TANK_POINTER_TEST_URL+'/events')).json();
 assert.deepEqual(rows.at(-1),{stop:true});assert.equal(errors.length,0);
} finally {await browser.close();}
"""
    subprocess.run(['node','--input-type=module'],input=script,text=True,check=True,
                   env={**os.environ,'TANK_POINTER_TEST_URL':base},timeout=30)


def test_native_tank_pointer_capture_release_cancel_and_stop(tmp_path):
    with socket.socket() as probe:
        probe.bind(('127.0.0.1',0));port=probe.getsockname()[1]
    env={**os.environ,'TANK_POINTER_TEST_PORT':str(port)}
    env.pop('PYTEST_CURRENT_TEST',None)
    with (tmp_path/'server.log').open('w') as log:
        process=subprocess.Popen([sys.executable,__file__,'--serve'],env=env,stdout=log,stderr=subprocess.STDOUT)
        try:
            base=f'http://127.0.0.1:{port}';ready=False;deadline=time.monotonic()+20
            while not ready and time.monotonic()<deadline and process.poll() is None:
                try:
                    urllib.request.urlopen(base+'/events',timeout=.5).close();ready=True
                except (OSError,TimeoutError):time.sleep(.1)
            assert ready,(tmp_path/'server.log').read_text()
            check_widget(base)
        finally:
            process.terminate()
            try:process.wait(timeout=5)
            except subprocess.TimeoutExpired:process.kill();process.wait(timeout=5)


if __name__=='__main__':
    serve_widget()
