"""FloatingNotes - a floating notes bar for Autodesk Fusion.

- The bar is a palette (a separate HTML window) above the Fusion window; drag it by its title bar.
- Notes are stored in the design's attributes (design.attributes), i.e. inside the project file.
- Position and size are remembered in settings.json.
"""
import json
import os
import threading
import traceback

import adsk.core
import adsk.fusion

APP = adsk.core.Application.get()
UI = APP.userInterface

ADDIN_DIR = os.path.dirname(os.path.realpath(__file__))
SETTINGS_PATH = os.path.join(ADDIN_DIR, 'settings.json')
LOG_PATH = os.path.join(ADDIN_DIR, 'FloatingNotes.log')
RESOURCES_DIR = os.path.join(ADDIN_DIR, 'resources')

PALETTE_ID = 'FloatingNotes_palette'
PALETTE_TITLE = 'Notes'
PALETTE_HTML = os.path.join(ADDIN_DIR, 'palette', 'notes.html').replace('\\', '/')

CMD_ID = 'FloatingNotes_toggle'
CMD_NAME = 'Floating Notes'
CMD_TOOLTIP = 'Show or hide the floating notes bar'
PANEL_ID = 'SolidScriptsAddinsPanel'   # Design > Utilities > Add-Ins
QAT_ID = 'QAT'                         # quick access toolbar (top left, always visible)

CUSTOM_EVENT_ID = 'FloatingNotes_tick'
TICK_SECONDS = 0.2

ATTR_GROUP = 'FloatingNotes'
ATTR_NAME = 'notes'

MIN_WIDTH = 240
MIN_HEIGHT = 220
FLOATING = adsk.core.PaletteDockingStates.PaletteDockStateFloating

DEFAULTS = {
    'left': 140,
    'top': 180,
    'width': 340,
    'height': 300,
}

_settings = dict(DEFAULTS)
_palette = None
_handlers = []              # keep references so handlers are not garbage collected
_doc_activated_handler = None
_startup_handler = None
_tick_handler = None
_tick_thread = None
_tick_count = 0
_resize_check = None
_tokens = {}                # token -> Document (a late save still reaches the right project)
_token_counter = 0


def log(msg):
    line = '[FloatingNotes] ' + str(msg)
    try:
        APP.log(line)
    except Exception:
        pass
    try:
        with open(LOG_PATH, 'a', encoding='utf-8') as f:
            f.write(line + '\n')
    except Exception:
        pass


# ---------------------------------------------------------------- settings

def load_settings():
    global _settings
    _settings = dict(DEFAULTS)
    try:
        with open(SETTINGS_PATH, 'r', encoding='utf-8') as f:
            data = json.load(f)
        if isinstance(data, dict):
            # Migrate old expandedW/expandedH keys if present
            if 'width' not in data and 'expandedW' in data:
                data['width'] = data['expandedW']
            if 'height' not in data and 'expandedH' in data:
                data['height'] = data['expandedH']
            for k in DEFAULTS:
                if k in data:
                    _settings[k] = data[k]
    except FileNotFoundError:
        pass
    except Exception:
        log('Could not read settings.json:\n' + traceback.format_exc())

    if not isinstance(_settings.get('width'), (int, float)) or _settings['width'] < MIN_WIDTH:
        _settings['width'] = DEFAULTS['width']
    if not isinstance(_settings.get('height'), (int, float)) or _settings['height'] < MIN_HEIGHT:
        _settings['height'] = DEFAULTS['height']


def save_settings():
    try:
        with open(SETTINGS_PATH, 'w', encoding='utf-8') as f:
            json.dump(_settings, f, indent=2)
    except Exception:
        log('Could not write settings.json:\n' + traceback.format_exc())


# ---------------------------------------------------------------- notes stored in the project

def get_design(doc):
    if doc is None:
        return None
    try:
        product = doc.products.itemByProductType('DesignProductType')
        return adsk.fusion.Design.cast(product)
    except Exception:
        return None


def read_notes(doc):
    """Returns the notes text, or None if the document has no 3D design."""
    design = get_design(doc)
    if design is None:
        return None
    attr = design.attributes.itemByName(ATTR_GROUP, ATTR_NAME)
    if attr is None:
        return ''
    try:
        return json.loads(attr.value).get('text', '')
    except Exception:
        return attr.value


def write_notes(doc, text):
    design = get_design(doc)
    if design is None:
        raise RuntimeError('The document has no 3D design.')
    attr = design.attributes.itemByName(ATTR_GROUP, ATTR_NAME)
    if text == '':
        if attr is not None:
            attr.deleteMe()
        return
    payload = json.dumps({'v': 1, 'text': text}, ensure_ascii=False)
    if attr is not None:
        attr.value = payload
    else:
        design.attributes.add(ATTR_GROUP, ATTR_NAME, payload)


# ---------------------------------------------------------------- communication with the HTML page

def send(action, data):
    if _palette is not None:
        _palette.sendInfoToHTML(action, json.dumps(data, ensure_ascii=False))


def push_document(doc):
    """Sends a document's notes and a fresh token for that document to the palette."""
    global _token_counter
    _token_counter += 1
    token = str(_token_counter)
    _tokens[token] = doc
    for old in list(_tokens.keys())[:-8]:
        del _tokens[old]

    text = None
    name = ''
    try:
        if doc is not None:
            name = doc.name
            text = read_notes(doc)
    except Exception:
        log('Error reading notes:\n' + traceback.format_exc())
    send('load', {
        'token': token,
        'available': text is not None,
        'text': text or '',
        'docName': name,
    })


def on_save(data):
    token = data.get('token')
    doc = _tokens.get(token)
    if doc is None or not doc.isValid:
        send('saved', {'token': token, 'ok': False, 'error': 'The project is already closed.'})
        return
    try:
        write_notes(doc, data.get('text', ''))
        send('saved', {'token': token, 'ok': True, 'modified': bool(doc.isModified)})
    except Exception as e:
        log('Error saving notes:\n' + traceback.format_exc())
        send('saved', {'token': token, 'ok': False, 'error': str(e)})


# ---------------------------------------------------------------- window geometry

def target_size():
    w = max(MIN_WIDTH, int(_settings.get('width', DEFAULTS['width'])))
    h = max(MIN_HEIGHT, int(_settings.get('height', DEFAULTS['height'])))
    return w, h


def apply_geometry():
    p = _palette
    if p is None:
        return
    try:
        if p.dockingState != FLOATING:
            return
        w, h = target_size()
        p.setPosition(int(_settings['left']), int(_settings['top']))
        p.setSize(int(w), int(h))
        request_size_check(w, h)
    except Exception:
        log('apply_geometry:\n' + traceback.format_exc())


def request_size_check(w, h):
    global _resize_check
    _resize_check = {'w': int(w), 'h': int(h), 'ticks': 5, 'stage': 0}


def check_resize():
    global _resize_check
    c = _resize_check
    if c is None:
        return
    c['ticks'] -= 1
    if c['ticks'] > 0:
        return
    p = _palette
    if p is None:
        _resize_check = None
        return
    got = (p.width, p.height)
    if abs(got[0] - c['w']) <= 4 and abs(got[1] - c['h']) <= 4:
        log('Resize OK: wanted %sx%s, got %sx%s' % (c['w'], c['h'], got[0], got[1]))
        _resize_check = None
        return
    if c['stage'] == 0:
        log('setSize had no effect: wanted %sx%s, got %sx%s; trying width/height properties'
            % (c['w'], c['h'], got[0], got[1]))
        try:
            p.width = c['w']
            p.height = c['h']
        except Exception:
            log('Setting width/height failed:\n' + traceback.format_exc())
        c['stage'] = 1
        c['ticks'] = 5
        return
    log('Properties had no effect either (got %sx%s)' % (got[0], got[1]))
    _resize_check = None


def remember_geometry():
    """Remembers position and size when the palette is expanded (not rolled up by native [-] button)."""
    if _resize_check is not None:
        return
    p = _palette
    if p is None or not p.isVisible or p.dockingState != FLOATING:
        return
    before = dict(_settings)
    _settings['left'], _settings['top'] = p.left, p.top
    # When user clicks Fusion's native [-] shade button on the title bar, p.height drops to ~40-70px.
    # Ignore small heights so we never overwrite the expanded height with the rolled-up title bar height!
    if p.width >= MIN_WIDTH and p.height >= MIN_HEIGHT:
        _settings['width'], _settings['height'] = p.width, p.height
    if _settings != before:
        save_settings()


def on_tick():
    global _tick_count
    if _palette is None:
        return
    check_resize()
    p = _palette
    if p is None or not p.isVisible or p.dockingState != FLOATING:
        return
    _tick_count += 1
    if _tick_count % 10 == 0:
        remember_geometry()


def on_ready():
    log('Palette page loaded')
    apply_geometry()
    push_document(APP.activeDocument)


# ---------------------------------------------------------------- event handlers

class IncomingHandler(adsk.core.HTMLEventHandler):
    def notify(self, args):
        try:
            h = adsk.core.HTMLEventArgs.cast(args)
            action = h.action
            try:
                data = json.loads(h.data) if h.data else {}
            except Exception:
                data = {}
            if action == 'save':
                on_save(data)
            elif action == 'ready':
                on_ready()
            elif action == 'reload':
                push_document(APP.activeDocument)
        except Exception:
            log(traceback.format_exc())


class DocActivatedHandler(adsk.core.DocumentEventHandler):
    def notify(self, args):
        try:
            a = adsk.core.DocumentEventArgs.cast(args)
            push_document(a.document)
        except Exception:
            log(traceback.format_exc())


class TickHandler(adsk.core.CustomEventHandler):
    def notify(self, args):
        try:
            on_tick()
        except Exception:
            log(traceback.format_exc())


class TickThread(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.stop_flag = threading.Event()

    def run(self):
        while not self.stop_flag.wait(TICK_SECONDS):
            try:
                APP.fireCustomEvent(CUSTOM_EVENT_ID, '')
            except Exception:
                pass


class StartupCompletedHandler(adsk.core.ApplicationEventHandler):
    def notify(self, args):
        try:
            start_ui()
        except Exception:
            log(traceback.format_exc())


class ToggleExecuteHandler(adsk.core.CommandEventHandler):
    def notify(self, args):
        try:
            p = UI.palettes.itemById(PALETTE_ID)
            if p is None:
                create_palette()
                return
            p.isVisible = not p.isVisible
            if p.isVisible:
                apply_geometry()
                push_document(APP.activeDocument)
        except Exception:
            log(traceback.format_exc())


class ToggleCreatedHandler(adsk.core.CommandCreatedEventHandler):
    def notify(self, args):
        try:
            cmd = adsk.core.CommandCreatedEventArgs.cast(args).command
            h = ToggleExecuteHandler()
            cmd.execute.add(h)
            _handlers.append(h)
        except Exception:
            log(traceback.format_exc())


# ---------------------------------------------------------------- building the UI

def create_palette():
    global _palette
    old = UI.palettes.itemById(PALETTE_ID)
    if old is not None:
        old.deleteMe()

    w, h = target_size()
    _palette = UI.palettes.add(PALETTE_ID, PALETTE_TITLE, PALETTE_HTML,
                               True, True, True, int(w), int(h), True)
    try:
        _palette.setPosition(int(_settings['left']), int(_settings['top']))
    except Exception:
        log('setPosition at startup failed:\n' + traceback.format_exc())

    try:
        _palette.setSize(int(w), int(h))
    except Exception:
        log('setSize at startup failed:\n' + traceback.format_exc())

    h_in = IncomingHandler()
    _palette.incomingFromHTML.add(h_in)
    _handlers.append(h_in)

    try:
        _palette.isVisible = True
    except Exception:
        log('isVisible:\n' + traceback.format_exc())
    request_size_check(w, h)
    log('Palette created: visible=%s left=%s top=%s width=%s height=%s'
        % (_palette.isVisible, _palette.left, _palette.top, _palette.width, _palette.height))


def remove_controls():
    for toolbar_id in (PANEL_ID, QAT_ID):
        try:
            container = UI.allToolbarPanels.itemById(toolbar_id) if toolbar_id == PANEL_ID \
                else UI.toolbars.itemById(toolbar_id)
            if container is not None:
                ctrl = container.controls.itemById(CMD_ID)
                if ctrl is not None:
                    ctrl.deleteMe()
        except Exception:
            pass


def create_button():
    remove_controls()
    cmd_def = UI.commandDefinitions.itemById(CMD_ID)
    if cmd_def is not None:
        cmd_def.deleteMe()
    cmd_def = UI.commandDefinitions.addButtonDefinition(CMD_ID, CMD_NAME, CMD_TOOLTIP, RESOURCES_DIR)
    h = ToggleCreatedHandler()
    cmd_def.commandCreated.add(h)
    _handlers.append(h)

    try:
        panel = UI.allToolbarPanels.itemById(PANEL_ID)
        if panel is not None:
            ctrl = panel.controls.addCommand(cmd_def)
            ctrl.isPromoted = True
            ctrl.isPromotedByDefault = True
    except Exception:
        log('Add-Ins panel button:\n' + traceback.format_exc())

    try:
        qat = UI.toolbars.itemById(QAT_ID)
        if qat is not None:
            qat.controls.addCommand(cmd_def)
    except Exception:
        log('Quick access toolbar button:\n' + traceback.format_exc())


def start_tick():
    global _tick_handler, _tick_thread
    try:
        APP.unregisterCustomEvent(CUSTOM_EVENT_ID)
    except Exception:
        pass
    event = APP.registerCustomEvent(CUSTOM_EVENT_ID)
    _tick_handler = TickHandler()
    event.add(_tick_handler)
    _tick_thread = TickThread()
    _tick_thread.start()


def stop_tick():
    global _tick_handler, _tick_thread
    if _tick_thread is not None:
        _tick_thread.stop_flag.set()
        _tick_thread = None
    try:
        APP.unregisterCustomEvent(CUSTOM_EVENT_ID)
    except Exception:
        pass
    _tick_handler = None


def start_ui():
    create_palette()
    start_tick()


def run(context):
    global _doc_activated_handler, _startup_handler
    try:
        try:
            open(LOG_PATH, 'w', encoding='utf-8').close()
        except Exception:
            pass
        log('run() called; isStartupComplete=%s' % getattr(APP, 'isStartupComplete', 'n/a'))
        load_settings()
        create_button()
        _doc_activated_handler = DocActivatedHandler()
        APP.documentActivated.add(_doc_activated_handler)

        if getattr(APP, 'isStartupComplete', True):
            start_ui()
        else:
            try:
                _startup_handler = StartupCompletedHandler()
                APP.startupCompleted.add(_startup_handler)
                log('Waiting for startupCompleted')
            except Exception:
                log('startupCompleted unavailable, creating the palette now:\n' + traceback.format_exc())
                start_ui()
        log('run() finished')
    except Exception:
        UI.messageBox('FloatingNotes - startup error:\n' + traceback.format_exc())


def stop(context):
    global _palette, _doc_activated_handler, _startup_handler
    try:
        try:
            remember_geometry()
        except Exception:
            pass
        stop_tick()
        if _startup_handler is not None:
            try:
                APP.startupCompleted.remove(_startup_handler)
            except Exception:
                pass
            _startup_handler = None
        if _doc_activated_handler is not None:
            APP.documentActivated.remove(_doc_activated_handler)
            _doc_activated_handler = None

        p = UI.palettes.itemById(PALETTE_ID)
        if p is not None:
            p.deleteMe()
        _palette = None

        remove_controls()
        cmd_def = UI.commandDefinitions.itemById(CMD_ID)
        if cmd_def is not None:
            cmd_def.deleteMe()
        _handlers.clear()
    except Exception:
        UI.messageBox('FloatingNotes - shutdown error:\n' + traceback.format_exc())
