#!/1/bin/env python3
# -*- coding: UTF-8 -*-
"""
This file is covered by the GNU General Public License.
Copyright (C) Javi Dominguez 2021
"""

from contextlib import nullcontext
from functools import partial
from threading import Timer
from logHandler import log
import api
import ctypes
import locationHelper
import os
import screenBitmap
import wx

EVT_object = "Rectangle.event_referenceObjectChanged"
EVT_objectInside = "Rectangle.event_referenceObjectInsideFrame"
EVT_objectOverflow = "Rectangle.event_referenceObjectOverflowFrame"
EVT_insideWindow = "Rectangle.event_rectInsideWindow"
EVT_overflowWindow = "Rectangle.event_rectOverflowWindow"
MOVEMENT_IDLE_MS = 75

class Rectangle():
	""" Class that defines a virtual rectangle on the screen.
	This rectangle delimits the area of the screen from which a capture will be taken. """

	def __init__(self, top=0, left=0, width=0, height=0, *, outline=None):
		self._outline = outline
		self.__location = locationHelper.RectLTWH(top,left,width,height)
		self.__object = None
		self.__events = {event: [] for event in (
			EVT_object, EVT_objectInside, EVT_objectOverflow, EVT_insideWindow, EVT_overflowWindow,
		)}
		self._movementTimer = None
		self._movementBounds = None
		self._hitTestLocation = None

	def _setLocation(self, location):
		self.__location = location
		if self._outline is not None:
			self._outline.showFor(location)

	def fromObject(self, obj):
		if not hasattr(obj, "location"): raise TypeError("The argument must be an NVDA object")
		if not isinstance(obj.location,locationHelper.RectLTWH): raise TypeError("The location attribute must be a RectLTWH object")
		self.cancelPendingMovement()
		self.__object = obj
		self._setLocation(self.__delimit_object(obj))
		return self

	def getRGBQUAD_Array(self):
		""" Returns a screenBitmap.RGBQUAD_Array object with the pixels that the rectangle contains. """
		try:
			# Set the mouse pointer to invisible mode
			SPI_SETMOUSECURSOR = 0x0057
			SPIF_SENDCHANGE = 0x02
			transparentCursorFile = os.path.join(os.path.dirname(__file__), "TransparentCursor.cur")
			ctypes.windll.user32.SystemParametersInfoW(SPI_SETMOUSECURSOR, 0, transparentCursorFile, SPIF_SENDCHANGE)
			left, top, width, height = self.__location
			captureContext = self._outline.hiddenForCapture() if self._outline is not None else nullcontext()
			with captureContext:
				return screenBitmap.ScreenBitmap(width, height).captureImage(left, top, width, height)
		except Exception as inst:
			log.warning(Exception)
			return None
		finally:
			# Return the visible state to the mouse pointer.
			Timer(1.0, ctypes.windll.user32.SystemParametersInfoW, (SPI_SETMOUSECURSOR, 1, 0, SPIF_SENDCHANGE)).start()

	def getImage(self):
		""" Returns a wx.Image object with the screen image delimited by the rectangle. """
		pixels = self.getRGBQUAD_Array()
		if not pixels:
			return None
		# Win32 RGBQUAD stores blue, green, red and a reserved byte per pixel.
		bgrx = bytes(pixels)
		rgb = bytearray(self.width * self.height * 3)
		rgb[0::3] = bgrx[2::4]
		rgb[1::3] = bgrx[1::4]
		rgb[2::3] = bgrx[0::4]
		return wx.Image(self.width, self.height, rgb)

	def moveLeftEdge(self, step=1):
		x, y, w, h = self.__location
		x = x+step
		w = w+(-1*step)
		if x<0:
			return None
		if x > self.__location.right-10:
			return None
		self._applyMovement(locationHelper.RectLTWH(x, y, w, h))
		return x

	def moveRightEdge(self, step=1):
		x, y, w, h = self.__location
		w = w+step
		if x+w > api.getDesktopObject().location.width:
			return None
		if w < 10:
			return None
		self._applyMovement(locationHelper.RectLTWH(x, y, w, h))
		return x+w

	def moveTopEdge(self, step=1):
		x, y, w, h = self.__location
		y = y+step
		h = h+(-1*step)
		if y < 0:
			return None
		if y > self.__location.bottom-10:
			return None
		self._applyMovement(locationHelper.RectLTWH(x,y,w,h))
		return y

	def moveBottomEdge(self, step=1):
		x, y, w, h = self.__location
		h = h+step
		if h < 10:
			return None
		if y+h > api.getDesktopObject().location.height:
			return None
		self._applyMovement(locationHelper.RectLTWH(x, y, w, h))
		return y+h

	def expandOrShrink(self, step=1):
		try:
			location = api.getDesktopObject().location.intersection(self.__location.expandOrShrink(step))
		except:
			return False
		if location.width < 10 or location.height < 10:
			return False
		elif location == self.__location:
			return False
		else:
			self._applyMovement(location, followObject=False)
			return True

	def ratioObjectFrame(self, obj):
		if not hasattr(obj, "location"): raise TypeError("The argument must be an NVDA object")
		if not isinstance(obj.location,locationHelper.RectLTWH): raise TypeError("The location attribute must be a RectLTWH object")
		objloc = self.__location.intersection(self.__delimit_object(obj))
		return (objloc.width*objloc.height)/(self.__location.width*self.__location.height) if self.__location.width*self.__location.height > 0 else 0

	def ratioFrameObject(self, obj):
		if not hasattr(obj, "location"): raise TypeError("The argument must be an NVDA object")
		if not isinstance(obj.location,locationHelper.RectLTWH): raise TypeError("The location attribute must be a RectLTWH object")
		objloc = self.__delimit_object(obj)
		return (self.__location.width*self.__location.height)/(objloc.width*objloc.height)

	def isObjectInsideRectangle(self, obj=None):
		if obj is None: obj = self.object
		if not hasattr(obj, "location"): raise TypeError("The argument must be an NVDA object")
		if not isinstance(obj.location,locationHelper.RectLTWH): raise TypeError("The location attribute must be a RectLTWH object")
		return self.__location.isSuperset(self.__delimit_object(obj))

	def isRectangleInsideTheWindow(self):
		return self.__delimit_object(api.getForegroundObject()).isSuperset(self.__location)

	def adjustToObject(self):
		bounds = self._movementBoundsFor(self.object)
		if bounds is None:
			return False
		self._setLocation(bounds)
		return True

	def bind(self, event, func, *args, **kwargs):
		"""Register a callback for a rectangle or reference-object transition."""
		if event not in self.__events: raise TypeError("Unexpected rectangle event")
		if not callable(func): raise TypeError("Expected a callable")
		self.__events[event].append(partial(func, *args, **kwargs))

	def _notify(self, event):
		for callback in self.__events[event]:
			callback()

	def __hook_object(self, location):
		"""Prefer a centered object with at least as much overlap, or one fully inside."""
		obj = api.getDesktopObject().objectFromPoint(*location.center)
		if obj is None or obj == self.__object:
			return
		candidate = self.__delimit_object(obj)
		if candidate is None:
			return
		current = self._movementBoundsFor(self.__object)
		if current is not None:
			newOverlap = location.intersection(candidate)
			oldOverlap = location.intersection(current)
			if (newOverlap.width * newOverlap.height < oldOverlap.width * oldOverlap.height
				and not (location.isSuperset(candidate) and not location.isSuperset(current))):
				return
		self.__object = obj
		self._notify(EVT_object)

	def __delimit_object(self, obj):
		"""Clip an object's screen bounds to its successive containers."""
		location = getattr(obj, "location", None)
		if location is None:
			return None
		if not isinstance(location, locationHelper.RectLTWH):
			raise TypeError("The location attribute must be a RectLTWH object")
		while obj:
			obj = obj.container
			bounds = getattr(obj, "location", None)
			if bounds and bounds != (0,0,0,0):
				location = location.intersection(bounds)
		return location

	def _movementBoundsFor(self, obj):
		try:
			return self.__delimit_object(obj)
		except Exception:
			# A disappearing accessible object must not prevent a keyboard adjustment.
			log.debugWarning("Could not read screenshot movement bounds", exc_info=True)
			return None

	def _applyMovement(self, location, *, followObject=True):
		previous = self.__location
		self._setLocation(location)
		if self._movementTimer is None:
			# Only the first accepted step needs the two accessibility bounds.
			self._movementBounds = (
				self._movementBoundsFor(self.__object),
				self._movementBoundsFor(api.getForegroundObject()),
			)
			self._movementTimer = wx.PyTimer(partial(self._onMovementIdle, self._movementBounds))
		self._movementTimer.StartOnce(MOVEMENT_IDLE_MS)
		if followObject:
			# Symmetric resizing checks boundaries but does not choose a new reference.
			self._hitTestLocation = location
		obj, window = self._movementBounds
		if obj is not None:
			inside = location.isSuperset(obj)
			if previous.isSuperset(obj) != inside:
				self._notify(EVT_objectInside if inside else EVT_objectOverflow)
		if window is not None:
			inside = window.isSuperset(location)
			if window.isSuperset(previous) != inside:
				self._notify(EVT_insideWindow if inside else EVT_overflowWindow)

	def _onMovementIdle(self, bounds):
		# Ignore callbacks for bursts that have been canceled or flushed.
		if self._movementBounds is bounds:
			self.flushPendingMovement()

	def cancelPendingMovement(self):
		if self._movementTimer is not None:
			self._movementTimer.Stop()
			self._movementTimer = None
		self._movementBounds = None
		self._hitTestLocation = None

	def flushPendingMovement(self):
		location = self._hitTestLocation
		self.cancelPendingMovement()
		if location is not None:
			try:
				self.__hook_object(location)
			except Exception:
				log.debugWarning("Could not update the screenshot reference object", exc_info=True)

	@property
	def object(self):
		self.flushPendingMovement()
		return self.__object

	@property
	def location(self):
		return self.__location

	@property
	def top(self):
		return self.__location.top

	@property
	def left(self):
		return self.__location.left

	@property
	def height(self):
		return self.__location.height

	@property
	def width(self):
		return self.__location.width

	@property
	def right(self):
		return self.__location.right

	@property
	def bottom(self):
		return self.__location.bottom

	@property
	def topLeft(self):
		return self.__location.topLeft

	@property
	def topRight(self):
		return self.__location.topRight

	@property
	def bottomLeft(self):
		return self.__location.bottomLeft

	@property
	def bottomRight(self):
		return self.__location.bottomRight
