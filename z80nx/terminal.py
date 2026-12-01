from copy import copy
import io
import logging
import os
import select
import time
import tty
import termios
from typing import TextIO

class CharDev:
    def __init__(self, read_handle: TextIO, write_handle: TextIO):
        self.read_handle = read_handle
        self.write_handle = write_handle

        if self.read_handle is not None and self.read_handle.isatty(): 
            self.original_terminal = termios.tcgetattr(self.read_handle.fileno())
            self.raw = False

        self.write_state = None
        self.in_write_sequence = False
        self.in_long_write = False
        self.write_buffer = []

        self.read_buffer = []
        
    def raw_mode(self):    
        if self.read_handle is not None and self.read_handle.isatty() and not self.raw:
            #tty.setraw(self.read_handle.fileno())
            new_settings = termios.tcgetattr(self.read_handle.fileno())
            # Disable canonical mode (line buffering) and echo on input
            new_settings[3] &= ~(termios.ICANON | termios.ECHO)
            # Optional: Disable Ctrl+C / Ctrl+Z signal generation (true raw input)
            new_settings[3] &= ~termios.ISIG
            # Optional: Disable Ctrl+S / Ctrl+Q software flow control and CR-to-NL translation
            new_settings[0] &= ~(termios.IXON | termios.ICRNL)
            
            # Require at least 1 byte with 0 timeout
            new_settings[6][termios.VMIN] = 1
            new_settings[6][termios.VTIME] = 0
            
            termios.tcsetattr(self.read_handle.fileno(), termios.TCSANOW, new_settings)
            self.raw = True

    def cooked_mode(self):
        if self.read_handle is not None and self.read_handle.isatty() and self.raw:
            termios.tcsetattr(self.read_handle.fileno(), termios.TCSANOW, self.original_terminal)
            self.raw = False        

    def update_read_buffer(self, timeout: float=0.001):
        while True:
            s = select.select([self.read_handle.fileno()], [], [], timeout)
            if not len(s[0]):
                break
            self.read_buffer.append(ord(os.read(self.read_handle.fileno(), 1)))


    def status(self) -> int:
        if self.read_handle is None:
            return 0
        self.update_read_buffer()
        if self.read_buffer:
            return 0xff
        else:
            return 0
        
    def read(self) -> int:
        if self.read_handle is None:
            return 0
        while len(self.read_buffer) < 1:
            self.update_read_buffer()
        if not self.read_handle.isatty():
            return self.read_buffer.pop(0)

        # since we're a tty, we need to see what is in our buffer.  If
        # the buffer starts with something other than escape, just pass
        # it through
        if self.read_buffer[0] != 0x1b:
            return self.read_buffer.pop(0)
        self.update_read_buffer(timeout=0.3)

        # if we get here, we have an escape.  We need to differentiate
        # between a lone escape and an escape sequence.  If the buffer
        # length is 1 OR the 2nd chacter isn't '[' then it's not an
        # escape sequence
        if len(self.read_buffer) == 1 or self.read_buffer[1] != 0x5b:
            return self.read_buffer.pop(0)

        # so it looks like a CSI.  update the buffer to catch anything 
        # that might be waiting
        self.update_read_buffer()
        if len(self.read_buffer) < 3:
            # invalid escape...just return them.
            return self.read_buffer.pop(0)

        # so...the first few characters look like an escape.  Let's see
        # if they match anything I'm looking for.
        seq = (self.read_buffer.pop(0), self.read_buffer.pop(0), self.read_buffer.pop(0))
        match seq:
            case (0x1b, 0x5b, 0x41):
                # up
                self.read_buffer.insert(0, 0x0b)
            case (0x1b, 0x5b, 0x42):
                # down
                self.read_buffer.insert(0, 0x0a)
            case (0x1b, 0x5b, 0x43):
                # right
                self.read_buffer.insert(0, 0x0c)
            case (0x1b, 0x5b, 0x44):
                # left
                self.read_buffer.insert(0, 0x08)
            case (0x1b, 0x5b, 0x46):
                # end
                return -1
            case _:
                print(f"unknown escape: {seq}")
                for x in reversed(seq):
                    self.read_buffer.insert(0, x)

        return self.read_buffer.pop(0)


    def write(self, char: int):
        #time.sleep(0.025)
        if self.write_handle is None:
            return
        if not self.write_handle.isatty():
            self.write_handle.write(chr(char))
            self.write_handle.flush()

        # Function	            ADM-3A Code	 ADM-3A Hex	    VT100 Equivalent	VT100 Hex
        # Bell (Beep)	            ^G (BEL)	 0x07	        ^G (BEL)	            0x07
        # Cursor Left (Backspace)	^H (BS)	     0x08	        ESC [ D (or ^H)	        1B 5B 44
        # Cursor Down (Line Feed)	^J (LF)	     0x0A	        ESC [ B (or ^J)	        1B 5B 42
        # Cursor Up	            ^K (VT)	     0x0B	        ESC [ A 	            1B 5B 41
        # Cursor Right	        ^L (FF)	     0x0C	        ESC [ C	                1B 5B 43
        # Carriage Return	        ^M (CR)	     0x0D	        ^M (CR)	                0x0D
        # Unlock Keyboard	        ^N (SO)	     0x0E	        ESC [ 2 l (KAM reset)	1B 5B 32 6C
        # Lock Keyboard	        ^O (SI)	     0x0F	        ESC [ 2 h (KAM set)	    1B 5B 32 68
        # Clear Screen & Home	    ^Z (SUB)	 0x1A	        ESC [ 2 J ESC [ H	    1B 5B 32 4A 1B 5B 48
        # Cursor Home	            ^^ (RS)	     0x1E	        ESC [ H	                1B 5B 48
        # Direct Cursor Address	ESC = R C	 1B 3D <R> <C>	ESC [ <row> ; <col> H	1B 5B ... 3B ... 48
        #
        # ADM-3A+ Extensions. If your source software targets an ADM-3A+, 
        # it may also emit ESC T (Clear to End of Line) and 
        # ESC Y (Clear to End of Screen), which translate to 
        # VT100 ESC [ K and ESC [ J, respectively
        # 
        # vt100_row = ord(adm3a_R) - 31 and vt100_col = ord(adm3a_C) - 31
        # 
        # Function	        Kaypro On (ESC B)	Kaypro Off (ESC C)	VT100 On	 VT100 Off
        # Inverse video	    ESC B 0	            ESC C 0	            ESC [ 7 m	 ESC [ 27 m (VT220+) or ESC [ 0 m (resets all)
        # Reduced intensity	ESC B 1	            ESC C 1	            ESC [ 2 m    ESC [ 22 m (VT220+) or ESC [ 0 m
        # Blinking	        ESC B 2	            ESC C 2	            ESC [ 5 m	 ESC [ 25 m (VT220+) or ESC [ 0 m
        # Underlining	    ESC B 3	            ESC C 3	            ESC [ 4 m	 ESC [ 24 m (VT220+) or ESC [ 0 m
        # Cursor visibility	ESC B 4 (hide)	    ESC C 4 (show)	    ESC [ ? 25 l ESC [ ? 25 h (VT220+ / ANSI)

        bytelist = []
        match self.write_state:
            case None:
                # not doing anything special...yet?
                one_map = {
                    0x07: ('bell', [0x07]),
                    0x08: ('left', [0x1b, 0x5b, 0x44]),
                    0x0a: ('linefeed', [0x0a]),
                    0x0b: ('up', [0x1b, 0x5b, 0x41]),
                    0x0c: ('right', [0x1b, 0x5b, 0x43]),
                    0x0d: ('carriage return', [0x0d]),
                    0x0e: ('unlock keyboard', [0x1b, 0x5b, 0x32, 0x6c]),
                    0x0f: ('lock keyboard', [0x1b, 0x5b, 0x32, 0x68]),
                    0x18: ('kaypro-clear to eol', [0x1b, 0x5b, 0x4b]),
                    0x1a: ('clear screen', [0x1b, 0x5b, 0x32, 0x4a, 0x1b, 0x5b, 0x48]),
                    0x1e: ('cursor home', [0x1b, 0x5b, 0x48]),
                }
                if char == 0x1b:
                    # an escape, go to escape-1 state
                    self.write_state = 'escape-1'
                    self.write_buffer = [char]
                elif char in one_map:
                    # a 1:1 mapping
                    logging.debug(f"Terminal: {one_map[char][0]}")
                    bytelist = one_map[char][1]
                else:    
                    if char not in (13, 10) and char < 32:
                        logging.info(f"Writing character {char:x}")
                    bytelist = [char]

            case 'escape-1':
                two_map = {
                    0x54: ('adm-3a+ clear to eol', [0x1b, 0x5b, 0x4b]),
                    0x59: ('adm-3a+ clear to eos', [0x1b, 0x5b, 0x4c])
                }
                if char in two_map:
                    logging.debug(f"Terminal: {one_map[char][0]}")
                    bytelist = two_map[char][1]
                    self.write_state = None
                elif char in (0x42, 0x43):
                    # start of the attribute on/off sequence
                    self.write_buffer.append(char)
                    self.write_state = 'attr'
                elif char == 0x3d:
                    # start of the set position sequence
                    self.write_buffer.append(char)
                    self.write_state = 'setpos'
                else:
                    # we don't know what this is so dump the pair.
                    logging.warning(f"Terminal: Invalid second escape code: {char:x}")
                    bytelist = self.write_buffer
                    bytelist.append(char)
                    self.write_state = None

            case 'attr':
                # attribute set/reset.
                attr_map = {
                    '0': ('kaypro inverse', [0x1b, 0x5b, 0x37, 0x6d], [0x1b, 0x5b, 0x32, 0x37, 0x6d]),
                    '1': ('kaypro reduced', [0x1b, 0x5b, 0x32, 0x6d], [0x1b, 0x5b, 0x32, 0x32, 0x6d]),
                    '2': ('kaypro blink', [0x1b, 0x5b, 0x35, 0x6d], [0x1b, 0x5b, 0x32, 0x35, 0x6d]),
                    '3': ('kaypro underline', [0x1b, 0x5b, 0x34, 0x6d], [0x1b, 0x5b, 0x32, 0x34, 0x6d]),
                    '4': ('kaypro hide cursor', [0x1b, 0x5b, 0x3f, 0x32, 0x35, 0x6c], [0x1b, 0x5b, 0x3f, 0x32, 0x35, 0x68]),
                }
                if chr(char) in attr_map:
                    mode = self.write_buffer[-1] == 0x42
                    logging.debug(f"Terminal {attr_map[chr(char)][0]} {'on' if mode else 'off'}")
                    bytelist = attr_map[chr(char)][1 if mode else 2]
                    self.write_state = None
                else:
                    logging.warning(f"Terminal: invalid attribute set/reset code: {char:x}")
                    bytelist = self.write_buffer
                    bytelist.append(char)
                    self.write_state = None

            case 'setpos':
                # cursor set position
                self.write_buffer.append(char)
                if len(self.write_buffer) == 4:
                    vt100_row = self.write_buffer[2] - 31
                    vt100_col = self.write_buffer[3] - 31
                    logging.debug("Terminal: " + f"set cursor at row {vt100_row} column {vt100_col}")
                    bytelist = bytearray(f"\x1b[{vt100_row};{vt100_col}H", encoding='utf-8')
                    self.write_state = None

        # if we have anything to write, do it now.
        if bytelist:
            for b in bytelist:
                self.write_handle.write(chr(b))        
            self.write_handle.flush()
