# coding=utf-8
#
#  widget_stepper_arduino_control.py - Dashboard control panel for the
#  "Stepper motor via Arduino (UART)" output. Provides speed (RPM), distance
#  (index positions) and direction fields plus action buttons (Run / Rotate N /
#  +1 / Stop / Index +1 / Calibrate / Reset) right on the dashboard, driving the
#  output's channels via Mycodo's /output_mod GET endpoint.
#
#  Map the output channels (each is a separate "select channel" option below):
#    - on/off channel (CH0)  -> run / stop
#    - value  channel (CH1)  -> rotate signed index positions
#    - value  channel (CH2)  -> set signed RPM (sign = direction)
#    - on/off channel (CH4)  -> index +1 by sensor (closed loop)
#    - on/off channel (CH5)  -> calibrate to index mark
#    - on/off channel (CH6)  -> reset error latch
#  Run / Rotate N / +1 first set the speed (signed RPM) on CH2, then trigger.
#
#  NOTE: never put the widget unique_id (a UUID with hyphens) into a JS
#  identifier; use it only as a string key / element-id suffix / argument.
#
import logging

from flask_babel import lazy_gettext

from mycodo.utils.constraints_pass import constraints_pass_positive_value

logger = logging.getLogger(__name__)


WIDGET_INFORMATION = {
    'widget_name_unique': 'widget_stepper_arduino_control',
    'widget_name': 'Stepper control',
    'widget_library': '',
    'no_class': True,

    'message': 'Control panel for the "Stepper motor via Arduino (UART)" output. Select the output '
               'channels: the on/off channel (run/stop), the Rotate value channel, the Set-speed '
               'value channel, and optionally the Index/Calibrate/Reset on/off channels for '
               'closed-loop indexing. Then use the speed/positions/direction fields and the buttons '
               'on the dashboard.',

    'widget_width': 8,
    'widget_height': 7,

    'custom_options': [
        {'id': 'out_onoff', 'type': 'select_channel', 'default_value': '',
         'options_select': ['Output_Channels'],
         'name': 'Output channel: Run (on/off)',
         'phrase': 'Pick the on/off channel (CH0) of the stepper output'},
        {'id': 'out_rotate', 'type': 'select_channel', 'default_value': '',
         'options_select': ['Output_Channels'],
         'name': 'Output channel: Rotate (value)',
         'phrase': 'Pick the Rotate value channel (CH1) of the stepper output'},
        {'id': 'out_speed', 'type': 'select_channel', 'default_value': '',
         'options_select': ['Output_Channels'],
         'name': 'Output channel: Set speed (value)',
         'phrase': 'Pick the Set-speed value channel (CH2) of the stepper output'},
        {'id': 'out_index', 'type': 'select_channel', 'default_value': '',
         'options_select': ['Output_Channels'],
         'name': 'Output channel: Index +1 (on/off)',
         'phrase': 'Optional: pick the Index +1 channel (CH4) for closed-loop indexing'},
        {'id': 'out_calibrate', 'type': 'select_channel', 'default_value': '',
         'options_select': ['Output_Channels'],
         'name': 'Output channel: Calibrate (on/off)',
         'phrase': 'Optional: pick the Calibrate channel (CH5) for closed-loop indexing'},
        {'id': 'out_reset', 'type': 'select_channel', 'default_value': '',
         'options_select': ['Output_Channels'],
         'name': 'Output channel: Reset error latch (on/off)',
         'phrase': 'Optional: pick the Reset-error-latch channel (CH6)'},
        {'id': 'default_rpm', 'type': 'float', 'default_value': 0.5,
         'name': 'Default speed (output RPM)', 'phrase': 'Pre-filled speed value',
         'constraints_pass': constraints_pass_positive_value},
        {'id': 'default_positions', 'type': 'float', 'default_value': 1.0,
         'name': 'Default distance (index positions)', 'phrase': 'Pre-filled position count'},
    ],

    'widget_dashboard_head': """<!-- no head -->""",

    'widget_dashboard_title_bar':
        """<span style="padding-right: 0.5em; font-size: {{each_widget.font_em_name}}em">{{each_widget.name}}</span>""",

    'widget_dashboard_body': """
<div class="not-draggable" style="padding: 8px 10px; text-align: left;">
  <div class="row small-gutters" style="margin-bottom: 8px;">
    <div class="col">
      <label style="font-size: 0.82em; margin-bottom: 2px;">Speed (output RPM)</label>
      <input type="number" step="0.1" min="0" class="form-control form-control-sm"
             id="st-rpm-{{each_widget.unique_id}}" value="{{widget_options['default_rpm']}}">
    </div>
    <div class="col">
      <label style="font-size: 0.82em; margin-bottom: 2px;">Distance (positions)</label>
      <input type="number" step="1" min="0" class="form-control form-control-sm"
             id="st-pos-{{each_widget.unique_id}}" value="{{widget_options['default_positions']}}">
    </div>
    <div class="col">
      <label style="font-size: 0.82em; margin-bottom: 2px;">Direction</label>
      <select class="form-control form-control-sm" id="st-dir-{{each_widget.unique_id}}">
        <option value="1">Forward</option>
        <option value="-1">Reverse</option>
      </select>
    </div>
  </div>
  <div class="row small-gutters">
    <div class="col-auto" style="margin-bottom:4px;">
      <button type="button" class="btn btn-sm btn-success" id="st-run-{{each_widget.unique_id}}">Run</button>
    </div>
    <div class="col-auto" style="margin-bottom:4px;">
      <button type="button" class="btn btn-sm btn-primary" id="st-rot-{{each_widget.unique_id}}">Rotate N</button>
    </div>
    <div class="col-auto" style="margin-bottom:4px;">
      <button type="button" class="btn btn-sm btn-primary" id="st-one-{{each_widget.unique_id}}">+1</button>
    </div>
    <div class="col-auto" style="margin-bottom:4px;">
      <button type="button" class="btn btn-sm btn-danger" id="st-stop-{{each_widget.unique_id}}">STOP</button>
    </div>
    <div class="col-auto" style="margin-bottom:4px;">
      <button type="button" class="btn btn-sm btn-info" id="st-idx-{{each_widget.unique_id}}">Index +1</button>
    </div>
    <div class="col-auto" style="margin-bottom:4px;">
      <button type="button" class="btn btn-sm btn-info" id="st-cal-{{each_widget.unique_id}}">Calibrate</button>
    </div>
    <div class="col-auto" style="margin-bottom:4px;">
      <button type="button" class="btn btn-sm btn-secondary" id="st-rst-{{each_widget.unique_id}}">Reset</button>
    </div>
  </div>
  <div id="st-msg-{{each_widget.unique_id}}" style="font-size: 0.8em; color: #888; margin-top: 6px; min-height: 1.1em;"></div>
</div>
""",

    'widget_dashboard_js': """
  function stpSend(path, cb) {
    $.ajax({
      type: 'GET',
      url: '/output_mod/' + path,
      success: function(data) {
        if (typeof toastr !== 'undefined') {
          if (('' + data).startsWith('SUCCESS')) { toastr['success']('Stepper: ' + data); }
          else { toastr['warning']('Stepper: ' + data); }
        }
        if (cb) { cb(true, data); }
      },
      error: function(xhr) {
        if (typeof toastr !== 'undefined') { toastr['error']('Stepper error: ' + (xhr ? xhr.status : '?')); }
        if (cb) { cb(false, xhr); }
      }
    });
  }
""",

    'widget_dashboard_js_ready': """""",

    'widget_dashboard_js_ready_end': """
  window.stpCtl = window.stpCtl || {};
  window.stpCtl['{{each_widget.unique_id}}'] = {
    onoff: null, rotate: null, speed: null, index: null, calibrate: null, reset: null
  };
{%- set on = widget_options['out_onoff'] -%}
{%- set ro = widget_options['out_rotate'] -%}
{%- set sp = widget_options['out_speed'] -%}
{%- set ix = widget_options['out_index'] -%}
{%- set ca = widget_options['out_calibrate'] -%}
{%- set rs = widget_options['out_reset'] -%}
{%- if on and ',' in on %}
  window.stpCtl['{{each_widget.unique_id}}'].onoff = {dev: '{{on.split(',')[0]}}', ch: '{{on.split(',')[1]}}'};
{%- endif %}
{%- if ro and ',' in ro %}
  window.stpCtl['{{each_widget.unique_id}}'].rotate = {dev: '{{ro.split(',')[0]}}', ch: '{{ro.split(',')[1]}}'};
{%- endif %}
{%- if sp and ',' in sp %}
  window.stpCtl['{{each_widget.unique_id}}'].speed = {dev: '{{sp.split(',')[0]}}', ch: '{{sp.split(',')[1]}}'};
{%- endif %}
{%- if ix and ',' in ix %}
  window.stpCtl['{{each_widget.unique_id}}'].index = {dev: '{{ix.split(',')[0]}}', ch: '{{ix.split(',')[1]}}'};
{%- endif %}
{%- if ca and ',' in ca %}
  window.stpCtl['{{each_widget.unique_id}}'].calibrate = {dev: '{{ca.split(',')[0]}}', ch: '{{ca.split(',')[1]}}'};
{%- endif %}
{%- if rs and ',' in rs %}
  window.stpCtl['{{each_widget.unique_id}}'].reset = {dev: '{{rs.split(',')[0]}}', ch: '{{rs.split(',')[1]}}'};
{%- endif %}

  (function () {
    var wid = '{{each_widget.unique_id}}';
    var cfg = window.stpCtl[wid];
    var msg = document.getElementById('st-msg-' + wid);
    function note(t) { if (msg) { msg.innerHTML = t; } }

    function inputs() {
      var rpm = parseFloat(document.getElementById('st-rpm-' + wid).value) || 0;
      var pos = parseFloat(document.getElementById('st-pos-' + wid).value) || 0;
      var dir = parseInt(document.getElementById('st-dir-' + wid).value, 10) || 1;
      return {rpm: rpm, pos: pos, dir: dir};
    }
    function modPath(slot, state, type, amount) {
      return slot.dev + '/' + slot.ch + '/' + state + '/' + type + '/' + amount;
    }
    function setSpeedThen(v, cb) {
      if (!cfg.speed) { note('Set-speed channel not configured'); if (cb) cb(); return; }
      var signedRpm = (v.rpm * v.dir);
      stpSend(modPath(cfg.speed, 'on', 'value', signedRpm), function () { if (cb) cb(); });
    }

    var bRun = document.getElementById('st-run-' + wid);
    var bRot = document.getElementById('st-rot-' + wid);
    var bOne = document.getElementById('st-one-' + wid);
    var bStop = document.getElementById('st-stop-' + wid);
    var bIdx = document.getElementById('st-idx-' + wid);
    var bCal = document.getElementById('st-cal-' + wid);
    var bRst = document.getElementById('st-rst-' + wid);

    if (bRun) bRun.onclick = function () {
      if (!cfg.onoff) { note('on/off channel not configured'); return; }
      var v = inputs(); note('Run @ ' + v.rpm + ' RPM, dir ' + v.dir);
      setSpeedThen(v, function () { stpSend(modPath(cfg.onoff, 'on', 'sec', '0')); });
    };
    if (bRot) bRot.onclick = function () {
      if (!cfg.rotate) { note('rotate channel not configured'); return; }
      var v = inputs(); var signedPos = v.pos * v.dir;
      note('Rotate ' + signedPos + ' positions @ ' + v.rpm + ' RPM');
      setSpeedThen(v, function () { stpSend(modPath(cfg.rotate, 'on', 'value', signedPos)); });
    };
    if (bOne) bOne.onclick = function () {
      if (!cfg.rotate) { note('rotate channel not configured'); return; }
      var v = inputs(); var signedPos = 1 * v.dir;
      note('Rotate ' + signedPos + ' position @ ' + v.rpm + ' RPM');
      setSpeedThen(v, function () { stpSend(modPath(cfg.rotate, 'on', 'value', signedPos)); });
    };
    if (bStop) bStop.onclick = function () {
      if (!cfg.onoff) { note('on/off channel not configured'); return; }
      note('STOP'); stpSend(modPath(cfg.onoff, 'off', 'sec', '0'));
    };
    if (bIdx) bIdx.onclick = function () {
      if (!cfg.index) { note('index channel not configured'); return; }
      note('Index +1 by sensor'); stpSend(modPath(cfg.index, 'on', 'sec', '0'));
    };
    if (bCal) bCal.onclick = function () {
      if (!cfg.calibrate) { note('calibrate channel not configured'); return; }
      note('Calibrate to index mark'); stpSend(modPath(cfg.calibrate, 'on', 'sec', '0'));
    };
    if (bRst) bRst.onclick = function () {
      if (!cfg.reset) { note('reset channel not configured'); return; }
      note('Reset error latch'); stpSend(modPath(cfg.reset, 'on', 'sec', '0'));
    };
  })();
"""
}
