#!/usr/bin/env python3
"""Test late D-Bus acknowledgements without injecting input or running commands.

Run under dbus-run-session. The service has a unique test name and never exports
org.gnome.Shell; the production client uses the real Gio transport to this stub.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'linux'))
from wgestures import diagnostics
from wgestures.evdev_backend import DeviceActions, ShellBridge

SERVICE = r'''
from gi.repository import Gio, GLib
import json, sys, time
xml = '<node><interface name="org.gnome.Shell.Extensions.CrossGestures"><method name="ExecuteAction"><arg type="s" direction="in"/><arg type="s" direction="out"/></method></interface></node>'
node = Gio.DBusNodeInfo.new_for_xml(xml)
loop = GLib.MainLoop()
def on_method(connection, sender, path, interface, method, parameters, invocation):
    payload = json.loads(parameters.unpack()[0])
    print('executed', flush=True)
    if payload['action']['command'] == 'delay': time.sleep(0.4)
    invocation.return_value(GLib.Variant('(s)', ('{"ok":true}',)))
def acquired(connection, name):
    connection.register_object('/org/gnome/Shell/Extensions/CrossGestures', node.interfaces[0], on_method, None, None)
def named(connection, name): print('ready', flush=True)
owner = Gio.bus_own_name(Gio.BusType.SESSION, sys.argv[1], Gio.BusNameOwnerFlags.NONE, acquired, named, None)
loop.run()
'''


def main():
    name = 'org.crossgestures.TestShell.p{0}'.format(os.getpid())
    service = subprocess.Popen([sys.executable, '-u', '-c', SERVICE, name],
                               stdout=subprocess.PIPE, text=True)
    try:
        if service.stdout.readline().strip() != 'ready':
            raise RuntimeError('Test service did not acquire its bus name')
        call = diagnostics._dbus_call
        def transport(_destination, *args, **kwargs):
            return call(name, *args, **kwargs)
        bridge = ShellBridge.__new__(ShellBridge)
        bridge.available = True
        bridge.last_motion = 0
        with mock.patch.object(diagnostics, '_dbus_call', side_effect=transport), \
                mock.patch('wgestures.evdev_backend.subprocess.Popen') as local:
            try:
                DeviceActions(None, None, bridge).execute(
                    {'type': 'CommandAction', 'command': 'delay'}, {})
            except RuntimeError as error:
                if '未重试' not in str(error): raise
            else:
                raise AssertionError('Delayed acknowledgement was not rejected')
            local.assert_not_called()
            if service.stdout.readline().strip() != 'executed':
                raise AssertionError('Remote action did not execute')
            # Give the late reply time to arrive, then verify normal delivery.
            import time
            time.sleep(0.25)
            bridge.available = True
            assert DeviceActions(None, None, bridge).execute(
                {'type': 'CommandAction', 'command': 'fast'}, {}) is True
            local.assert_not_called()
            assert service.stdout.readline().strip() == 'executed'
        print(json.dumps({'passed': True, 'lateReplyNotReplayed': True,
                          'normalDelivery': True, 'realCommandsExecuted': 0}))
    finally:
        service.terminate()
        service.wait(timeout=3)
        service.stdout.close()


if __name__ == '__main__':
    main()
