"""Keyboard adjustment tests with a deterministic event loop and no running NVDA."""

import importlib.util
import sys
import unittest
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from test_captureArea import RectLTWH, handler, source


class Bounds(RectLTWH):
	@property
	def right(self):
		return self.left + self.width

	@property
	def bottom(self):
		return self.top + self.height

	@property
	def center(self):
		return self.left + self.width // 2, self.top + self.height // 2

	def isSuperset(self, other):
		return (self.left <= other.left and self.top <= other.top
			and self.right >= other.right and self.bottom >= other.bottom)

	def intersection(self, other):
		x, y = max(self.left, other.left), max(self.top, other.top)
		w, h = min(self.right, other.right) - x, min(self.bottom, other.bottom) - y
		return Bounds(x, y, w, h) if w > 0 and h > 0 else Bounds(0, 0, 0, 0)

	def expandOrShrink(self, step):
		return Bounds(self.left - step, self.top - step, self.width + 2 * step, self.height + 2 * step)


class Clock:
	def __init__(self):
		self.now = 0
		self.timers = []

	def timer(self, callback):
		timer = Mock(callback=callback, deadline=None)
		timer.StartOnce.side_effect = lambda delay: setattr(timer, "deadline", self.now + delay)
		timer.Stop.side_effect = lambda: setattr(timer, "deadline", None)
		self.timers.append(timer)
		return timer

	def advance(self, ms):
		self.now += ms
		for timer in self.timers:
			if timer.deadline is not None and timer.deadline <= self.now:
				timer.deadline = None
				timer.callback()


def accessible(location, container=None):
	return SimpleNamespace(location=location, container=container, role=1, name="")


def loadWizard():
	# Import the real gesture and lifecycle methods, replacing NVDA and wx at the boundary.
	spec = importlib.util.spec_from_file_location("edgeTestPlugin", source.with_name("__init__.py"))
	wizard = importlib.util.module_from_spec(spec)
	wizard._ = str
	modules = {name: MagicMock() for name in (
		"addonHandler", "api", "braille", "config", "contentRecog", "controlTypes", "globalCommands",
		"globalVars", "gui", "inputCore", "keyboardHandler", "mouseHandler", "scriptHandler", "tones",
		"ui", "vision", "winInputHook", "winUser", "wx", "edgeTestPlugin.captureOutline",
		"edgeTestPlugin.configHelper", "edgeTestPlugin.actualizadorRecursos",
	)}
	modules.update({
		"globalPluginHandler": SimpleNamespace(GlobalPlugin=object),
		"edgeTestPlugin": wizard,
		"edgeTestPlugin.gui": ModuleType("gui"),
		"edgeTestPlugin.rectangleHandler": handler,
	})
	with patch.dict(sys.modules, modules):
		spec.loader.exec_module(wizard)
	return wizard


class EdgeAdjustmentTests(unittest.TestCase):
	def setUp(self):
		self.clock = Clock()
		self.desktop = accessible(Bounds(0, 0, 1000, 800))
		self.window = accessible(Bounds(10, 10, 200, 200), self.desktop)
		self.ref = accessible(Bounds(20, 20, 40, 40), self.window)
		self.desktop.objectFromPoint = Mock(return_value=self.ref)
		self.api = Mock()
		self.api.getDesktopObject.return_value = self.desktop
		self.api.getForegroundObject.return_value = self.window
		self.enterContext(patch.multiple(handler, api=self.api, wx=SimpleNamespace(PyTimer=self.clock.timer),
			locationHelper=SimpleNamespace(RectLTWH=Bounds)))
		self.enterContext(patch("threading.Thread.start", side_effect=AssertionError("unexpected worker")))
		self.rect = handler.Rectangle().fromObject(self.ref)

	def test_repeated_gesture_applies_every_step_with_and_without_outline(self):
		wizard = loadWizard()
		wizard.config.conf.profiles = [{"screenshots": {"step": 1}}]
		# Count reads of one shared ancestor independently of the lookup implementation.
		ancestorLocation = Mock(return_value=self.desktop.location)
		class Ancestor:
			location = property(lambda self: ancestorLocation())
			container = None

		parent = Ancestor()
		for _ in range(25):
			parent = accessible(self.desktop.location, parent)
		self.ref.container = parent
		for visible in (False, True):
			with self.subTest(outline=visible):
				outline = Mock() if visible else None
				rect = handler.Rectangle(outline=outline).fromObject(self.ref)
				plugin = object.__new__(wizard.GlobalPlugin)
				plugin.rectangle, plugin.lastGesture = rect, None
				gesture = SimpleNamespace(identifiers=["kb:control+rightArrow"])
				self.desktop.objectFromPoint.reset_mock()
				self.api.getForegroundObject.reset_mock()
				wizard.ui.message.reset_mock()
				ancestorLocation.reset_mock()
				for i in range(1, 121):
					plugin.script_expandRightward(gesture)
					self.assertEqual(rect.location, Bounds(20, 20, 40 + i, 40))
					self.assertEqual(wizard.ui.message.call_args.args[0].split()[-1], str(60 + i))
					if visible:
						outline.showFor.assert_called_with(rect.location)
					self.clock.advance(15)
				ancestorLocation.assert_called_once_with()
				self.assertEqual(wizard.ui.message.call_count, 120)
				self.api.getForegroundObject.assert_called_once_with()
				self.clock.advance(handler.MOVEMENT_IDLE_MS - 16)
				self.desktop.objectFromPoint.assert_not_called()
				self.clock.advance(1)
				self.desktop.objectFromPoint.assert_called_once_with(*rect.location.center)
				self.assertEqual(len(self.clock.timers), 2 if visible else 1)

	def test_screen_limits_zero_and_minimum_size(self):
		self.assertEqual(self.rect.moveTopEdge(-20), 0)
		self.assertEqual(self.rect.moveLeftEdge(-20), 0)
		self.assertEqual(self.rect.moveRightEdge(-50), 10)
		self.assertEqual(self.rect.moveBottomEdge(-50), 10)
		self.clock.advance(handler.MOVEMENT_IDLE_MS)
		self.desktop.objectFromPoint.reset_mock()
		for move, step in ((self.rect.moveTopEdge, -1), (self.rect.moveLeftEdge, -1),
				(self.rect.moveTopEdge, 1), (self.rect.moveLeftEdge, 1), (self.rect.moveRightEdge, -1),
				(self.rect.moveBottomEdge, -1), (self.rect.moveRightEdge, 991), (self.rect.moveBottomEdge, 791)):
			self.assertIsNone(move(step))
		self.assertEqual(self.rect.location, Bounds(0, 0, 10, 10))
		self.clock.advance(handler.MOVEMENT_IDLE_MS)
		self.desktop.objectFromPoint.assert_not_called()
		self.assertEqual(len(self.clock.timers), 1)

	def test_boundary_crossings_and_reentry_even_within_one_burst(self):
		events = []
		for event in (handler.EVT_objectInside, handler.EVT_objectOverflow,
				handler.EVT_insideWindow, handler.EVT_overflowWindow):
			self.rect.bind(event, events.append, event)
		for step in (-1, -1, 2, 150, 1, 1, -2):
			self.rect.moveRightEdge(step)
		self.assertEqual(events, [handler.EVT_objectOverflow, handler.EVT_objectInside,
			handler.EVT_overflowWindow, handler.EVT_insideWindow])
		self.desktop.objectFromPoint.assert_not_called()
		self.clock.advance(handler.MOVEMENT_IDLE_MS)
		self.window.location = Bounds(10, 10, 201, 200)
		self.rect.moveRightEdge(1)
		self.assertEqual(len(events), 4)
		self.rect.moveRightEdge(1)
		self.assertEqual(events[-1], handler.EVT_overflowWindow)

	def test_symmetric_resize_does_not_retarget(self):
		self.assertTrue(self.rect.expandOrShrink(3))
		self.clock.advance(handler.MOVEMENT_IDLE_MS)
		self.desktop.objectFromPoint.assert_not_called()
		self.rect.moveRightEdge(1)
		self.desktop.location = Bounds(0, 0, 70, 800)
		center = self.rect.location.center
		self.assertTrue(self.rect.expandOrShrink(20))
		self.assertNotEqual(center, self.rect.location.center)
		self.clock.advance(handler.MOVEMENT_IDLE_MS)
		self.desktop.objectFromPoint.assert_called_once_with(*center)

	def test_pending_reference_is_resolved_before_adjusting(self):
		# The original object no longer fits. The centered child is smaller but fits.
		child = accessible(Bounds(35, 35, 5, 5), self.window)
		self.desktop.objectFromPoint.return_value = child
		changed = Mock()
		self.rect.bind(handler.EVT_object, changed)
		self.rect.moveRightEdge(-10)
		center = self.rect.location.center
		self.assertTrue(self.rect.adjustToObject())
		self.assertEqual(self.rect.location, child.location)
		self.assertIs(self.rect.object, child)
		self.clock.advance(handler.MOVEMENT_IDLE_MS)
		self.desktop.objectFromPoint.assert_called_once_with(*center)
		changed.assert_called_once_with()

	def test_missing_or_weaker_candidate_keeps_reference(self):
		for candidate in (None, accessible(None), accessible(Bounds(25, 25, 2, 2))):
			self.desktop.objectFromPoint.return_value = candidate
			self.rect.moveRightEdge(1)
			self.assertIs(self.rect.object, self.ref)
		self.desktop.objectFromPoint.side_effect = RuntimeError("object disappeared")
		self.rect.moveRightEdge(1)
		self.assertIs(self.rect.object, self.ref)

	def test_capture_uses_latest_geometry_before_idle(self):
		pixels = object()
		backend = Mock()
		backend.ScreenBitmap.return_value.captureImage.return_value = pixels
		self.rect.moveTopEdge(3)
		self.rect.moveRightEdge(5)
		with patch.multiple(handler, screenBitmap=backend, ctypes=Mock(), Timer=Mock()):
			self.assertIs(self.rect.getRGBQUAD_Array(), pixels)
		backend.ScreenBitmap.return_value.captureImage.assert_called_once_with(20, 23, 45, 37)
		self.desktop.objectFromPoint.assert_not_called()
		self.clock.advance(handler.MOVEMENT_IDLE_MS)
		self.desktop.objectFromPoint.assert_called_once_with(*self.rect.location.center)

	def test_equal_overlap_retargets_and_unavailable_bounds_do_not_block_movement(self):
		child = accessible(self.ref.location, self.ref)
		self.desktop.objectFromPoint.return_value = child
		self.rect.moveRightEdge(1)
		self.assertIs(self.rect.object, child)

		class Unavailable:
			@property
			def location(self):
				raise RuntimeError("provider disconnected")

		child.container = Unavailable()
		self.desktop.objectFromPoint.return_value = self.ref
		self.assertEqual(self.rect.moveRightEdge(1), 62)
		self.assertIs(self.rect.object, self.ref)

	def test_gesture_reports_zero_at_the_screen_edge(self):
		wizard = loadWizard()
		wizard.config.conf.profiles = [{"screenshots": {"step": 5}}]
		plugin = object.__new__(wizard.GlobalPlugin)
		plugin.rectangle, plugin.lastGesture = self.rect, None
		plugin.script_wrongGesture = Mock()
		gesture = SimpleNamespace(identifiers=["kb:shift+leftArrow"])
		for _ in range(4):
			plugin.script_expandLeftward(gesture)
		self.assertEqual(wizard.ui.message.call_args.args[0].strip(), "0")
		plugin.script_wrongGesture.assert_not_called()
		plugin.script_expandLeftward(gesture)
		plugin.script_wrongGesture.assert_called_once_with(None)

	def test_ocr_keeps_reference_from_capture_even_after_wizard_unloads(self):
		wizard = loadWizard()
		plugin = object.__new__(wizard.GlobalPlugin)
		plugin.rectangle, plugin._outline = self.rect, None
		plugin.recognizer, plugin._actualizador = Mock(), Mock()
		self.rect.moveLeftEdge(1)
		child = accessible(Bounds(36, 36, 4, 4))
		self.desktop.objectFromPoint.return_value = child
		with patch.object(self.rect, "getRGBQUAD_Array", return_value=b"pixels"):
			plugin.script_OCR(None)
		callback = plugin.recognizer.recognize.call_args.args[-1]
		self.rect.fromObject(self.window)
		self.rect.moveRightEdge(1)
		plugin.terminate()
		self.clock.advance(handler.MOVEMENT_IDLE_MS)
		result = Mock()
		callback(result)
		result.makeTextInfo.assert_called_once_with(child, "all")
		self.assertEqual(self.desktop.objectFromPoint.call_count, 1)

	def test_reframing_cancels_stale_callback_without_flushing_next_burst(self):
		self.rect.moveTopEdge(1)
		stale = self.clock.timers[-1].callback
		self.rect.fromObject(self.window)
		self.rect.moveLeftEdge(1)
		stale()
		self.desktop.objectFromPoint.assert_not_called()
		self.clock.advance(handler.MOVEMENT_IDLE_MS)
		self.desktop.objectFromPoint.assert_called_once_with(*self.rect.location.center)

	def test_history_back_and_close_discard_obsolete_updates(self):
		wizard = loadWizard()
		plugin = object.__new__(wizard.GlobalPlugin)
		plugin.rectangle = self.rect
		plugin._outline = None
		plugin.oldRectangles = wizard.Stack()
		plugin.oldGestureBindings = {}
		plugin.clearGestureBindings = plugin.bindGestures = plugin.unlockMouse = Mock()
		plugin.script_rectangleInfo = Mock()
		self.rect.moveTopEdge(2)
		plugin.rectangleFromObject(self.window, verbose=False)
		self.desktop.objectFromPoint.assert_called_once_with(*self.rect.location.center)
		self.desktop.objectFromPoint.reset_mock()
		plugin.rectangle.moveRightEdge(2)
		plugin.script_goBack(SimpleNamespace(identifiers=[]))
		self.assertIs(plugin.rectangle, self.rect)
		plugin.rectangle.moveLeftEdge(2)
		plugin.finish()
		for timer in self.clock.timers:
			timer.callback()
		self.desktop.objectFromPoint.assert_not_called()
		self.assertIsNone(plugin.rectangle.object)
