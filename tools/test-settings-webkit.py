#!/usr/bin/env python3
"""Exercise the actual WebKit/native bridge with an isolated configuration."""
import argparse
import json
import os
import sys
import tempfile
import subprocess
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("--output-dir", required=True)
parser.add_argument("--installed", action="store_true", help="Test /usr/lib/wgestures after installing the Debian package")
args = parser.parse_args()
output = Path(args.output_dir).resolve()
output.mkdir(parents=True, exist_ok=True)
temporary = tempfile.TemporaryDirectory(prefix="crossgestures-ui-")
os.environ["XDG_CONFIG_HOME"] = temporary.name
os.environ["GSETTINGS_BACKEND"] = "memory"
if not args.installed:
    schema_dir = Path(temporary.name) / "schemas"
    schema_dir.mkdir()
    schema = Path(__file__).resolve().parents[1] / "gnome-extension/schemas/org.gnome.shell.extensions.wgestures.gschema.xml"
    (schema_dir / schema.name).write_bytes(schema.read_bytes())
    subprocess.run(["glib-compile-schemas", "--strict", str(schema_dir)], check=True)
    os.environ["GSETTINGS_SCHEMA_DIR"] = str(schema_dir)
sys.path.insert(0, "/usr/lib/wgestures" if args.installed else str(Path(__file__).resolve().parents[1] / "linux"))

from wgestures.webprefs import SettingsWindow, Gtk, GLib, WebKit2

application = Gtk.Application(application_id="com.jtl520.CrossGestures.SettingsTest")
application.register(None)
# Keep the renderer test isolated from the desktop input daemon.
from wgestures.settings_service import SettingsService
window = SettingsWindow(application, service=SettingsService())
window.show_all()
exit_status = [1]
stage = [0]


def evaluate(script, callback):
    def completed(web, result, _data):
        try:
            value = web.run_javascript_finish(result).get_js_value().to_string()
            callback(value)
        except Exception as error:
            print("JavaScript failure:", error, flush=True)
            Gtk.main_quit()
    window.web.run_javascript(script, None, completed, None)


def snapshot(name, callback):
    def completed(web, result, _data):
        try:
            surface = web.get_snapshot_finish(result)
            surface.write_to_png(str(output / name))
            callback()
        except Exception as error:
            print("Snapshot failure:", error, flush=True)
            Gtk.main_quit()
    window.web.get_snapshot(WebKit2.SnapshotRegion.VISIBLE, WebKit2.SnapshotOptions.NONE, None, completed, None)


inventory = (Path(__file__).with_name("settings-ui-inventory.js")).read_text(encoding="utf-8")


def start_checks():
    def captured(value):
        data = json.loads(value)
        (output / "settings-inventory.json").write_text(json.dumps(data, ensure_ascii=False, indent=2))
        evaluate(script, lambda _v: None)
    evaluate("JSON.stringify(" + inventory + ")", captured)


script = r"""
(async () => {
 const wait = async (predicate, attempts=150) => { for(let i=0;i<attempts;i++){if(predicate()) return;await new Promise(r=>setTimeout(r,40));} throw new Error('UI timeout'); };
 let checks = 0;
 const check = (value, message) => { checks++; if(!value) throw new Error(message); };
 try {
  check(Array.from(document.fonts).some(f=>f.family.includes('CrossGestures UI') && f.status==='loaded'),'Bundled UI font did not load');
  document.querySelector('[data-page="gestures"]').click();
  check(document.querySelectorAll('.gesture-item').length===4,'Default gestures missing');
  document.querySelector('.toolbar .primary').click();
  let fields=document.querySelectorAll('#dialog-body input'); fields[0].value='界面验收';
  document.querySelectorAll('.direction-tools button')[6].click();
  const actionType=document.querySelector('#dialog-body select[aria-label="动作类型"]');
  check(Array.from(actionType.options,o=>o.value).join(',') === 'ShortcutAction,CopyAction,PasteAction,WindowAction,CommandAction,LaunchAction,PauseAction,NoopAction','Shared gesture action choices differ');
  actionType.value='CommandAction';actionType.dispatchEvent(new Event('change'));
  document.querySelector('#dialog-body textarea').value='echo ui-test';
  document.querySelector('#dialog-form').requestSubmit();
  await wait(()=>document.querySelector('#modal').hidden);
  check(state.profiles[0].gestures.length===5,'Gesture was not saved');
  const saved=state.profiles[0].gestures.find(g=>g.name==='界面验收');
  check(saved.action.type==='CommandAction' && saved.action.command==='echo ui-test','Shared command did not save using Linux command backend');
  // Attempting a duplicate must leave the native store untouched.
  let rejected=false;
  try {await rpc('gestureSave',{revision:state.revision,profileId:'global',name:'重复',button:'right',directions:['up'],action:{type:'NoopAction'}});}catch(e){rejected=true;}
  check(rejected,'Duplicate gesture accepted');
  await mutate('gestureDelete',{profileId:'global',id:saved.id});
  document.querySelector('[data-page="profiles"]').click();
  document.querySelector('.toolbar .primary').click();
  fields=document.querySelectorAll('#dialog-body input');fields[0].value='界面验收应用';document.querySelector('textarea[aria-label=应用匹配]').value='CrossGesturesTest';
  document.querySelector('#dialog-form').requestSubmit();
  await wait(()=>document.querySelector('#modal').hidden);
  check(state.profiles.length===2,'Application was not saved');
  check(state.profiles[1].matchers.length===4 && state.profiles[1].matchers.every(m=>m.value==='CrossGesturesTest'),'Unqualified identifier should match native identity types');
  editProfile(state.profiles[1]);
  const rules=document.querySelector('textarea[aria-label=应用匹配]');
  check(rules.value==='CrossGesturesTest','Equivalent rules should display once');
  rules.value='wmClass=Editor\ndesktopId=editor.desktop';
  document.querySelector('#dialog-form').requestSubmit();
  await wait(()=>document.querySelector('#modal').hidden);
  check(state.profiles[1].matchers.length===2 && state.profiles[1].matchers[1].type==='desktopId','Typed identity rules lost');
  editProfile(state.profiles[1]);
  document.querySelector('#dialog-body input').value='新应用名';
  document.querySelector('#dialog-form').requestSubmit();
  await wait(()=>document.querySelector('#modal').hidden);
  check(state.profiles[1].matchers[0].type==='wmClass' && state.profiles[1].matchers[1].value==='editor.desktop','Existing rules changed on rename');
  await mutate('profileDelete',{id:state.profiles[1].id});
  document.querySelector('[data-page="backup"]').click();
  check([...document.querySelectorAll('.section-title')].some(h=>h.textContent==='完整备份'),'Full backup section missing');
  document.querySelector('[data-page="general"]').click();
  const generalKeys=()=>Array.from(document.querySelectorAll('.setting-row[data-setting]'),row=>row.dataset.setting);
  check(!generalKeys().includes('enabled') && !generalKeys().includes('segment-threshold'),'Platform-only general control is visible');
  const trail=()=>document.querySelector('[data-setting="show-path"] input');
  check(trail().checked,'Trail should be visible by default');
  trail().click();await wait(()=>!busy);
  check((await rpc('snapshot')).settings['show-path']===false && state.settings['show-command-name']===true,'Hiding trail should preserve the name label');
  trail().click();await wait(()=>!busy);
  await mutate('setting',{key:'enabled',value:false});
  const paused=document.querySelector('[data-setting="paused"] input');
  check(paused.checked,'Legacy disabled state should appear paused');
  paused.click();await wait(()=>!busy);
  check(state.settings.enabled && !state.settings.paused,'Resuming a legacy disabled profile did not enable gestures');
  const ctrlPanel=()=>document.querySelector('input[aria-label="单击 Ctrl 切换面板"]');
  check(ctrlPanel() && ctrlPanel().checked,'Ctrl panel entry should default to enabled');
  for(const value of [false,true]) {
    ctrlPanel().checked=value;ctrlPanel().dispatchEvent(new Event('change'));
    await wait(()=>!busy);
    check((await rpc('snapshot')).settings['ctrl-panel-enabled']===value,'Ctrl panel entry was not saved');
  }
  const expansion=document.querySelector('select[aria-label="默认状态"]');
  check(expansion && expansion.options.length===2,'Panel default state picker missing');
  check(expansion.value==='false','Panel should default to collapsed');
  for(const value of [true,false,true]) {
    expansion.value=String(value);expansion.dispatchEvent(new Event('change'));
    await wait(()=>!busy);
    check(state.settings['panel-default-expanded']===value,'Panel default state was not saved');
    check((await rpc('snapshot')).settings['panel-default-expanded']===value,'Native panel default state differs');
  }
  document.querySelector('[data-page="gestures"]').click();
  document.querySelector('[data-page="general"]').click();
  check(document.querySelector('select[aria-label="默认状态"]').value==='true','Panel default state lost on reload');
  const skin=document.querySelector('select[aria-label="面板皮肤"]');
  check(skin && skin.options.length===7,'Skin picker missing');
  for(const name of ['frost','graphite','navy','cream','celadon','violet','system']) {
    skin.value=name;skin.dispatchEvent(new Event('change'));
    await wait(()=>!busy);check(state.settings['panel-skin']===name,'Skin was not applied');
  }
  const scaleField=()=>document.querySelector('input[type="number"][aria-label="面板缩放"]');
  const scaleSlider=()=>document.querySelector('input[type="range"][aria-label="面板缩放滑块"]');
  check(scaleField() && scaleSlider(),'Panel scale controls missing');
  check(scaleField().value==='100' && scaleSlider().value==='100','Panel scale default changed');
  const nativeRpc=rpc;let scaleRequests=0;
  rpc=(method,params={})=>{if(method==='setting' && params.key==='panel-scale')scaleRequests++;return nativeRpc(method,params);};
  for(const value of [75,80,100]) {
    scaleField().value=String(value);scaleField().dispatchEvent(new Event('change'));
    await wait(()=>!busy);
    check(state.settings['panel-scale']===value && scaleSlider().value===String(value),'Panel scale integer was not saved: '+value);
    check((await rpc('snapshot')).settings['panel-scale']===value,'Native panel scale differs');
  }
  const beforeInvalid=scaleRequests;
  for(const value of ['', '49', '201', '75.5']) {
    scaleField().value=value;scaleField().dispatchEvent(new Event('change'));
    await new Promise(r=>setTimeout(r,30));
    check(!scaleField().checkValidity(),'Invalid scale unexpectedly passed HTML validation');
    check(scaleRequests===beforeInvalid && state.settings['panel-scale']===100,'Invalid scale was submitted: '+value);
  }
  scaleSlider().value='80';scaleSlider().dispatchEvent(new Event('input'));
  check(scaleField().value==='80' && state.settings['panel-scale']===100 && scaleRequests===beforeInvalid,'Slider preview unexpectedly saved');
  scaleSlider().dispatchEvent(new Event('change'));await wait(()=>!busy);
  check(state.settings['panel-scale']===80,'Slider value was not saved');
  // Use the actual native conflict response to verify the normal failure path.
  state.revision='stale-scale-test';scaleField().value='75';scaleField().dispatchEvent(new Event('change'));
  await wait(()=>!busy && document.querySelector('#save-status').textContent==='未保存');
  check(!document.querySelector('#toast').hidden && document.querySelector('#toast').textContent.length>0,'Save failure feedback disappeared');
  check(state.settings['panel-scale']===80 && scaleField().value==='80' && scaleSlider().value==='80','Failed scale save did not restore native value');
  scaleField().value='100';scaleField().dispatchEvent(new Event('change'));await wait(()=>!busy);
  check(state.settings['panel-scale']===100,'Panel scale was not restored');
  rpc=nativeRpc;
  const width=document.querySelector('input[aria-label="轨迹宽度"]');width.value='6.5';width.dispatchEvent(new Event('change'));
  await wait(()=>!busy);check(state.settings['path-width']===6.5,'Setting was not saved');
  await mutate('setting',{key:'path-width',value:4});
  await wait(()=>document.querySelector('#toast').hidden,180);
  window.__smoke={done:true,ok:true,checks};
 } catch(error) {window.__smoke={done:true,ok:false,error:error.stack};}
})();
'started';
"""


def poll():
    def result(value):
        status = json.loads(value)
        if status.get("ready") and stage[0] == 0:
            stage[0] = 1
            snapshot("ubuntu-general.png", start_checks)
        elif status.get("done") and stage[0] == 1:
            stage[0] = 2
            (output / "webkit-result.json").write_text(json.dumps(status, ensure_ascii=False, indent=2))
            print(json.dumps(status, ensure_ascii=False), flush=True)
            if not status.get("ok"):
                Gtk.main_quit()
                return
            evaluate("document.querySelector('.scale-control').scrollIntoView({block:'center'}); 'ok'",
                     lambda _v: GLib.timeout_add(200, capture_scale))
    evaluate("JSON.stringify(window.__smoke || {ready: typeof state !== 'undefined' && !!state && document.fonts.status==='loaded'})", result)
    return stage[0] < 2


def capture_gestures():
    def captured():
        evaluate("editGesture(state.profiles[0].gestures[0]); 'ok'", lambda _v: GLib.timeout_add(200, capture_dialog))
    snapshot("ubuntu-gestures.png", captured)
    return False


def capture_scale():
    def captured():
        evaluate("document.querySelector('[data-page=gestures]').click(); 'ok'",
                 lambda _v: GLib.timeout_add(200, capture_gestures))
    snapshot("ubuntu-panel-scale.png", captured)
    return False


def capture_dialog():
    def captured():
        evaluate("closeDialog();document.querySelector('[data-page=general]').click();'ok'", lambda _v: None)
        window.resize(660, 600)
        GLib.timeout_add(500, capture_narrow)
    snapshot("ubuntu-edit-gesture.png", captured)
    return False


def capture_narrow():
    def checked(value):
        result = json.loads(value)
        (output / "webkit-narrow-result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2))
        if not result["ok"]:
            print("Narrow scale control overflow:", value, flush=True)
            Gtk.main_quit()
            return
        def captured():
            exit_status[0] = 0
            Gtk.main_quit()
        snapshot("ubuntu-narrow.png", captured)
    evaluate("""JSON.stringify((()=>{
      const control=document.querySelector('.scale-control');
      control.scrollIntoView({block:'center'});
      const rect=control.getBoundingClientRect();
      return {ok:rect.left>=0 && rect.right<=innerWidth && document.documentElement.scrollWidth<=innerWidth,
        viewport:innerWidth,left:rect.left,right:rect.right,value:control.querySelector('input[type=number]').value};
    })())""", checked)
    return False


GLib.timeout_add(150, poll)
GLib.timeout_add_seconds(40, lambda: (print("UI test timeout", flush=True), Gtk.main_quit(), False)[2])
Gtk.main()
window.destroy()
temporary.cleanup()
sys.exit(exit_status[0])
