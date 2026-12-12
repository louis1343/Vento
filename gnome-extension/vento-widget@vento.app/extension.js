import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Pango from 'gi://Pango';
import Shell from 'gi://Shell';
import St from 'gi://St';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

const ICON_MAP = {
    'sun': 'weather-clear-symbolic',
    'cloud-sun': 'weather-few-clouds-symbolic',
    'cloud': 'weather-overcast-symbolic',
    'fog': 'weather-fog-symbolic',
    'rain': 'weather-showers-symbolic',
    'storm': 'weather-storm-symbolic',
    'snow': 'weather-snow-symbolic',
};

const BASE_W = 450;
const BASE_H = 200;
const DAY_RESET_SECONDS = 300;
const MAX_PAYLOAD_BYTES = 524288; // 512 KiB strict cap
const CANONICAL_DAYS = ['MON', 'TUE', 'WED', 'THU', 'FRI', 'SAT', 'SUN'];

export default class VentoWidgetExtension extends Extension {
    enable() {
        this._settings = this.getSettings();
        this._dragging = false;
        this._pointerMoved = false;
        this._grabStartX = 0;
        this._grabStartY = 0;
        this._origX = 0;
        this._origY = 0;
        this._lastSnapshot = null;
        this._dayResetSourceId = null;
        this._refreshSourceId = null;
        this._payloadInFlight = false;

        this._buildWidget();
        this._reconcileSelectedDayTimer();
        this._watchEncryptedSnapshot();
        this._fetchWidgetPayloadAsync();
        this._startRefreshTimer();

        this._settingsChangedId = this._settings.connect('changed', (_s, key) => {
            this._applyGeometryFromSettings();
            if (key === 'selected-day' || key === 'selected-day-updated-at')
                this._reconcileSelectedDayTimer();
            if (this._lastSnapshot)
                this._renderSnapshot(this._lastSnapshot);
        });
    }

    disable() {
        if (this._dayResetSourceId) {
            GLib.source_remove(this._dayResetSourceId);
            this._dayResetSourceId = null;
        }
        if (this._refreshSourceId) {
            GLib.source_remove(this._refreshSourceId);
            this._refreshSourceId = null;
        }
        if (this._fileMonitor) {
            this._fileMonitor.cancel();
            this._fileMonitor = null;
        }
        if (this._settings && this._settingsChangedId) {
            this._settings.disconnect(this._settingsChangedId);
            this._settingsChangedId = null;
        }
        if (this._stageEventId) {
            global.stage.disconnect(this._stageEventId);
            this._stageEventId = null;
        }
        if (this._container) {
            this._container.destroy();
            this._container = null;
        }
        this._settings = null;
    }

    _encryptedSnapshotPath() {
        return GLib.build_filenamev([GLib.get_user_data_dir(), 'vento', 'widget-state.enc']);
    }

    _ventoBinaryPath() {
        const localBin = GLib.build_filenamev([GLib.get_home_dir(), '.local', 'bin', 'vento']);
        if (GLib.file_test(localBin, GLib.FileTest.IS_EXECUTABLE))
            return localBin;
        return GLib.find_program_in_path('vento') || localBin;
    }

    _launchAppSubprocess(args) {
        try {
            const bin = this._ventoBinaryPath();
            Gio.Subprocess.new([bin, ...args], Gio.SubprocessFlags.STDOUT_SILENCE | Gio.SubprocessFlags.STDERR_SILENCE);
        } catch (e) {
            console.error(`Vento subprocess error: ${e}`);
        }
    }

    _fetchWidgetPayloadAsync() {
        if (this._payloadInFlight)
            return;
        const bin = this._ventoBinaryPath();
        if (!GLib.file_test(bin, GLib.FileTest.IS_EXECUTABLE))
            return;

        this._payloadInFlight = true;
        try {
            const proc = Gio.Subprocess.new(
                [bin, '--widget-payload'],
                Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_SILENCE,
            );
            proc.communicate_utf8_async(null, null, (sub, res) => {
                this._payloadInFlight = false;
                try {
                    const [ok, stdout] = sub.communicate_utf8_finish(res);
                    if (!ok || !stdout || stdout.length > MAX_PAYLOAD_BYTES)
                        return;
                    const snap = JSON.parse(stdout);
                    if (!snap || typeof snap !== 'object')
                        return;
                    this._lastSnapshot = snap;
                    this._renderSnapshot(snap);
                } catch (err) {
                    console.error(`Vento --widget-payload parse error: ${err}`);
                }
            });
        } catch (e) {
            this._payloadInFlight = false;
            console.error(`Vento --widget-payload spawn error: ${e}`);
        }
    }

    _buildWidget() {
        this._container = new St.BoxLayout({
            vertical: true,
            reactive: true,
            track_hover: true,
        });

        this._card = new St.BoxLayout({
            style_class: 'vento-liquid-widget',
            vertical: true,
            reactive: true,
            track_hover: true,
            x_expand: true,
            y_expand: true,
        });

        try {
            const blur = new Shell.BlurEffect({
                brightness: 0.98,
                sigma: 20,
                mode: Shell.BlurMode.BACKGROUND,
            });
            this._card.add_effect_with_name('vento-blur', blur);
        } catch (_e) {}

        // Upper Grid: 2 Columns (justify-content: space-between)
        const upperGrid = new St.BoxLayout({
            x_expand: true,
            y_expand: true,
        });

        // Left Column: Active City Name (priority header) -> Date -> Hero Temp + Unit
        const leftCol = new St.BoxLayout({
            vertical: true,
            x_expand: true,
            y_align: Clutter.ActorAlign.CENTER,
        });
        this._cityLabel = new St.Label({
            style_class: 'vento-city-label',
            text: '📍 Vento',
        });
        this._cityLabel.clutter_text.set_ellipsize(Pango.EllipsizeMode.NONE);

        this._dateLabel = new St.Label({
            style_class: 'vento-date-label',
            text: 'Loading forecast...',
        });
        this._dateLabel.clutter_text.set_ellipsize(Pango.EllipsizeMode.END);

        const tempRow = new St.BoxLayout({
            y_align: Clutter.ActorAlign.END,
        });
        this._tempLabel = new St.Label({
            style_class: 'vento-hero-temp',
            text: '--°',
            y_align: Clutter.ActorAlign.END,
        });
        this._unitLabel = new St.Label({
            style_class: 'vento-hero-unit',
            text: 'C',
            y_align: Clutter.ActorAlign.END,
        });
        tempRow.add_child(this._tempLabel);
        tempRow.add_child(this._unitLabel);

        leftCol.add_child(this._cityLabel);
        leftCol.add_child(this._dateLabel);
        leftCol.add_child(tempRow);

        // Right Column: 28px Icon, Feels Like, High/Low Pills
        const rightCol = new St.BoxLayout({
            vertical: true,
            y_align: Clutter.ActorAlign.CENTER,
            style: 'spacing: 7px;',
        });
        this._weatherIcon = new St.Icon({
            style_class: 'vento-weather-icon',
            icon_name: 'weather-clear-symbolic',
            icon_size: 28,
            x_align: Clutter.ActorAlign.START,
        });
        this._feelsLabel = new St.Label({
            style_class: 'vento-feels-label',
            text: 'Feels like --°',
        });
        this._pillsRow = new St.BoxLayout();
        this._highPill = new St.Label({style_class: 'vento-hl-pill', text: '↑ --°'});
        this._lowPill = new St.Label({style_class: 'vento-hl-pill', text: '↓ --°'});
        this._pillsRow.add_child(this._highPill);
        this._pillsRow.add_child(this._lowPill);
        rightCol.add_child(this._weatherIcon);
        rightCol.add_child(this._feelsLabel);
        rightCol.add_child(this._pillsRow);

        upperGrid.add_child(leftCol);
        upperGrid.add_child(rightCol);

        // Bottom Strip: 7-Day Interactive Selector
        this._daysBox = new St.BoxLayout({
            x_expand: true,
            y_align: Clutter.ActorAlign.END,
        });
        this._dayButtons = [];
        for (const d of CANONICAL_DAYS) {
            const btn = new St.Button({
                style_class: 'vento-day-pill',
                label: d,
                reactive: true,
                can_focus: true,
                x_expand: true,
            });
            btn.connect('clicked', () => {
                this._onDayClicked(d);
            });
            this._daysBox.add_child(btn);
            this._dayButtons.push({day: d, btn});
        }

        this._card.add_child(upperGrid);
        this._card.add_child(this._daysBox);
        this._container.add_child(this._card);
        Main.layoutManager._backgroundGroup.add_child(this._container);

        this._wireInteractions();
        this._applyGeometryFromSettings();
    }

    _reconcileSelectedDayTimer() {
        if (this._dayResetSourceId) {
            GLib.source_remove(this._dayResetSourceId);
            this._dayResetSourceId = null;
        }
        if (!this._settings)
            return 0;

        const selIdx = this._settings.get_int('selected-day');
        if (selIdx <= 0)
            return 0;

        const nowSec = Math.floor(Date.now() / 1000);
        const updatedAt = this._settings.get_int64('selected-day-updated-at');
        const elapsed = nowSec - updatedAt;

        if (updatedAt <= 0 || elapsed >= DAY_RESET_SECONDS) {
            this._settings.set_int('selected-day', 0);
            this._settings.set_int64('selected-day-updated-at', 0);
            return 0;
        }

        const remaining = Math.max(1, DAY_RESET_SECONDS - elapsed);
        this._dayResetSourceId = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, remaining, () => {
            this._dayResetSourceId = null;
            if (this._settings) {
                this._settings.set_int('selected-day', 0);
                this._settings.set_int64('selected-day-updated-at', 0);
                if (this._lastSnapshot)
                    this._renderSnapshot(this._lastSnapshot);
            }
            return GLib.SOURCE_REMOVE;
        });
        return selIdx;
    }

    _onDayClicked(dayShort) {
        if (!this._lastSnapshot || this._lastSnapshot.locked)
            return;
        const unified = this._lastSnapshot.unified || {};
        const daily = Array.isArray(unified.daily) ? unified.daily : [];
        const match = daily.find(d => String(d.dayShort) === dayShort);
        if (match && this._settings) {
            const idx = Math.max(0, Math.min(6, Number(match.index) || 0));
            const nowSec = idx > 0 ? Math.floor(Date.now() / 1000) : 0;
            this._settings.set_int('selected-day', idx);
            this._settings.set_int64('selected-day-updated-at', nowSec);
            this._reconcileSelectedDayTimer();
            this._renderSnapshot(this._lastSnapshot);
        }
    }

    _wireInteractions() {
        this._card.connect('button-press-event', (_actor, event) => {
            if (event.get_button() !== 1)
                return Clutter.EVENT_PROPAGATE;
            const [sx, sy] = event.get_coords();
            this._grabStartX = sx;
            this._grabStartY = sy;
            this._origX = this._container.x;
            this._origY = this._container.y;
            this._pointerMoved = false;
            if (!this._settings.get_boolean('locked'))
                this._dragging = true;
            return Clutter.EVENT_STOP;
        });

        this._card.connect('scroll-event', (_actor, event) => {
            if (this._settings.get_boolean('locked'))
                return Clutter.EVENT_PROPAGATE;
            if (!(event.get_state() & Clutter.ModifierType.CONTROL_MASK))
                return Clutter.EVENT_PROPAGATE;
            const dir = event.get_scroll_direction();
            let s = this._settings.get_double('scale');
            if (dir === Clutter.ScrollDirection.UP)
                s = Math.min(2.2, s + 0.06);
            else if (dir === Clutter.ScrollDirection.DOWN)
                s = Math.max(0.65, s - 0.06);
            s = Math.round(s * 1000) / 1000;
            this._settings.set_double('scale', s);
            this._settings.set_int('width', Math.round(BASE_W * s));
            this._settings.set_int('height', Math.round(BASE_H * s));
            return Clutter.EVENT_STOP;
        });

        this._stageEventId = global.stage.connect('captured-event', (_stage, event) => {
            const etype = event.type();
            if (etype === Clutter.EventType.MOTION && this._dragging) {
                const [cx, cy] = event.get_coords();
                const dx = cx - this._grabStartX;
                const dy = cy - this._grabStartY;
                if (Math.hypot(dx, dy) > 5)
                    this._pointerMoved = true;
                if (this._pointerMoved) {
                    const nextX = Math.max(0, Math.min(global.stage.width - 100, Math.round(this._origX + dx)));
                    const nextY = Math.max(0, Math.min(global.stage.height - 80, Math.round(this._origY + dy)));
                    this._container.set_position(nextX, nextY);
                    return Clutter.EVENT_STOP;
                }
            }
            if (etype === Clutter.EventType.BUTTON_RELEASE && this._dragging) {
                const moved = this._pointerMoved;
                this._dragging = false;
                if (moved) {
                    this._settings.set_int('pos-x', Math.round(this._container.x));
                    this._settings.set_int('pos-y', Math.round(this._container.y));
                    return Clutter.EVENT_STOP;
                }
                if (event.get_button() === 1) {
                    this._launchAppSubprocess(['--focus']);
                    return Clutter.EVENT_STOP;
                }
            }
            return Clutter.EVENT_PROPAGATE;
        });
    }

    _applyGeometryFromSettings() {
        if (!this._container || !this._card)
            return;
        const x = this._settings.get_int('pos-x');
        const y = this._settings.get_int('pos-y');
        const s = Math.max(0.65, Math.min(2.2, this._settings.get_double('scale')));
        const w = Math.round(BASE_W * s);
        const h = Math.round(BASE_H * s);
        this._container.set_position(x, y);
        this._card.set_size(w, h);
        this._card.set_style(`padding: ${Math.round(18 * s)}px ${Math.round(24 * s)}px; border-radius: ${Math.round(24 * s)}px;`);
        this._cityLabel.set_style(`font-size: ${Math.round(13.5 * s)}px;`);
        this._dateLabel.set_style(`font-size: ${Math.round(11.5 * s)}px;`);
        this._tempLabel.set_style(`font-size: ${Math.round(60 * s)}px; line-height: 0.95;`);
        this._unitLabel.set_style(`font-size: ${Math.round(38 * s)}px; margin-bottom: ${Math.round(6 * s)}px;`);
        this._weatherIcon.set_icon_size(Math.round(28 * s));
        this._feelsLabel.set_style(`font-size: ${Math.round(13 * s)}px;`);
        const pStyle = `font-size: ${Math.round(12.5 * s)}px; border-radius: ${Math.round(10 * s)}px;`;
        this._highPill.set_style(pStyle);
        this._lowPill.set_style(pStyle);
        for (const item of this._dayButtons)
            item.btn.set_style(`font-size: ${Math.round(12 * s)}px;`);
    }

    _watchEncryptedSnapshot() {
        const file = Gio.File.new_for_path(this._encryptedSnapshotPath());
        try {
            this._fileMonitor = file.monitor_file(Gio.FileMonitorFlags.NONE, null);
            this._fileMonitor.connect('changed', (_m, _f, _o, eventType) => {
                if (
                    eventType === Gio.FileMonitorEvent.CHANGES_DONE_HINT ||
                    eventType === Gio.FileMonitorEvent.CREATED ||
                    eventType === Gio.FileMonitorEvent.CHANGED
                )
                    this._fetchWidgetPayloadAsync();
            });
        } catch (_e) {}
    }

    _renderSnapshot(snap) {
        if (!snap)
            return;

        if (snap.locked === true) {
            this._cityLabel.text = 'Vento · Locked';
            this._dateLabel.text = 'Click to unlock';
            this._tempLabel.text = '--';
            this._unitLabel.text = '';
            this._weatherIcon.icon_name = 'changes-prevent-symbolic';
            this._feelsLabel.text = 'Vault locked';
            this._highPill.text = '↑ --';
            this._lowPill.text = '↓ --';
            this._pillsRow.visible = false;
            this._daysBox.visible = false;
            for (const item of this._dayButtons)
                item.btn.style_class = 'vento-day-pill';
            return;
        }

        this._pillsRow.visible = true;
        this._daysBox.visible = true;

        const unified = snap.unified || snap;
        if (!unified || !unified.current)
            return;

        const locName = String(unified.location?.name || 'Vento');
        const cur = unified.current;
        const daily = Array.isArray(unified.daily) ? unified.daily : [];
        const selIdx = this._reconcileSelectedDayTimer();
        const selDay = (selIdx > 0 && selIdx < daily.length) ? daily[selIdx] : null;

        const dispDate = selDay ? selDay.formattedDate : cur.formattedDate;
        const dispTemp = selDay ? selDay.temp : cur.temp;
        const dispFeels = selDay ? selDay.feelsLike : cur.feelsLike;
        const dispHigh = selDay ? selDay.high : cur.high;
        const dispLow = selDay ? selDay.low : cur.low;
        const dispIcon = selDay ? selDay.icon : cur.icon;
        const activeShort = selDay ? selDay.dayShort : (daily[0]?.dayShort || 'MON');

        this._cityLabel.text = `📍 ${locName}`;
        this._dateLabel.text = String(dispDate || '');
        this._tempLabel.text = `${dispTemp}°`;
        this._unitLabel.text = String(cur.unit || 'C');
        this._weatherIcon.icon_name = ICON_MAP[String(dispIcon || 'sun')] || 'weather-clear-symbolic';
        this._feelsLabel.text = `Feels like ${dispFeels}°`;
        this._highPill.text = `↑ ${dispHigh}°`;
        this._lowPill.text = `↓ ${dispLow}°`;

        for (const item of this._dayButtons)
            item.btn.style_class = item.day === activeShort ? 'vento-day-pill-active' : 'vento-day-pill';
    }

    _startRefreshTimer() {
        const mins = Math.max(5, this._settings.get_int('refresh-minutes'));
        this._refreshSourceId = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, mins * 60, () => {
            this._launchAppSubprocess(['--refresh-widget']);
            return GLib.SOURCE_CONTINUE;
        });
    }
}
