// Run only in a private Shell, for example:
// CROSSGESTURES_LABEL_REPORT_DIR=/tmp/panel-label-results dbus-run-session -- \
//   gnome-shell-test-tool --headless --extension <extension.zip> \
//   tools/gnome-panel-label-smoke.js
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Pango from 'gi://Pango';
import Shell from 'gi://Shell';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as Scripting from 'resource:///org/gnome/shell/ui/scripting.js';

function check(value, message) {
    if (!value) throw new Error(message);
}

export async function run() {
    await Scripting.sleep(1000);
    check(GLib.get_user_config_dir() !== GLib.build_filenamev([GLib.get_home_dir(), '.config']),
        'This test requires an isolated XDG configuration directory');
    const output = GLib.getenv('CROSSGESTURES_LABEL_REPORT_DIR');
    check(output?.startsWith('/'), 'Set CROSSGESTURES_LABEL_REPORT_DIR to an absolute output directory');
    GLib.mkdir_with_parents(output, 0o700);
    const record = Main.extensionManager.lookup('wgestures@yingdev.com');
    check(record?.state === 1, 'Extension is not enabled');
    const panel = record.stateObj._panel;
    const settings = new Gio.Settings({schema_id: 'org.gnome.desktop.interface'});
    const originalScale = settings.get_double('text-scaling-factor');
    const names = [
        'Antigravity', 'ChatGPT', 'Visual Studio Code', '中文名称比较长的软件',
        'VeryLongUnbrokenApplicationNameForLayoutRegression',
    ];
    const config = panel._store.load().config;
    config.pages[0].slots = Array.from({length: 16}, (_, index) => index < names.length ? {
        id: `label-smoke-${index}`, type: 'application', label: names[index], target: '/usr/bin/true',
    } : null);
    panel._store.save(config);
    record.stateObj._settings.set_string('panel-skin', 'frost');
    const reports = [];
    Main.overview.hide();
    try {
        for (const scale of [1, 1.25]) {
            panel.close();
            settings.set_double('text-scaling-factor', scale);
            await Scripting.sleep(250);
            panel._dirty = true;
            panel.showAt(640, 360);
            await Scripting.sleep(300);
            const tiles = panel.actor.get_children().slice(1, -1)
                .flatMap(row => row.get_children());
            const data = tiles.map((tile, index) => {
                const label = tile.get_child().get_children()[1];
                const text = label.clutter_text;
                const layout = text.get_layout();
                const [tx, ty] = tile.get_transformed_position();
                const [tw, th] = tile.get_transformed_size();
                const [lx, ly] = label.get_transformed_position();
                const [lw, lh] = label.get_transformed_size();
                const font = label.get_theme_node().get_font();
                return {index, name: label.text, font: font.to_string(),
                    fontSize: font.get_size() / Pango.SCALE,
                    lines: layout.get_line_count(), ellipsized: layout.is_ellipsized(),
                    layoutHeight: layout.get_height(),
                    wrapped: layout.is_wrapped(), tile: {x: tx, y: ty, width: tw, height: th},
                    label: {x: lx, y: ly, width: lw, height: lh},
                    textPixels: layout.get_pixel_size()};
            });
            const [px, py] = panel.actor.get_transformed_position();
            const [pw, ph] = panel.actor.get_transformed_size();
            const screenshot = Gio.File.new_for_path(GLib.build_filenamev([output, `panel-label-${scale}.png`]));
            const stream = screenshot.replace(null, false, Gio.FileCreateFlags.NONE, null);
            try {
                await new Shell.Screenshot().screenshot_area(
                    Math.max(0, Math.floor(px) - 12), Math.max(0, Math.floor(py) - 12),
                    Math.ceil(pw) + 24, Math.ceil(ph) + 24, stream);
            } finally {
                stream.close(null);
            }
            const item = {scale, panel: {width: pw, height: ph}, screenshot: screenshot.get_path(), tiles: data};
            reports.push(item);
            GLib.file_set_contents(GLib.build_filenamev([output, 'layout.json']),
                new TextEncoder().encode(JSON.stringify(reports, null, 2)));

            const widths = data.map(tile => tile.tile.width);
            check(Math.max(...widths) - Math.min(...widths) <= 1,
                `Long names widened individual tiles at scale ${scale}`);
            for (const tile of data) {
                check(tile.lines <= 2, `${tile.name} exceeds two lines at scale ${scale}`);
                check(tile.textPixels[1] <= tile.label.height + 1,
                    `${tile.name} text is taller than its allocated label at scale ${scale}`);
                check(tile.label.x >= tile.tile.x - 1 && tile.label.x + tile.label.width <= tile.tile.x + tile.tile.width + 1 &&
                    tile.label.y >= tile.tile.y - 1 && tile.label.y + tile.label.height <= tile.tile.y + tile.tile.height + 1,
                `${tile.name} extends outside its tile at scale ${scale}`);
            }
            for (const name of ['Antigravity', 'ChatGPT', 'Visual Studio Code'])
                check(!data.find(tile => tile.name === name).ellipsized,
                    `${name} should fit completely at scale ${scale}`);
            print(`CROSSGESTURES_PANEL_LABEL_SCALE_${scale}=passed`);
        }
        check(Math.abs(reports[0].panel.width - reports[1].panel.width) <= 1,
            'Larger text must not change the fixed panel grid width');
    } finally {
        panel.close();
        settings.set_double('text-scaling-factor', originalScale);
        await Main.extensionManager.disableExtension(record.uuid);
    }
}
