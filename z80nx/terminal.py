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
            new_settings[0] &= ~(termios.IXON)
            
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
        olen = len(self.read_buffer)
        while True:
            s = select.select([self.read_handle.fileno()], [], [], timeout)
            if not len(s[0]):
                break
            self.read_buffer.append(ord(os.read(self.read_handle.fileno(), 1)))
            
        if len(self.read_buffer) != olen:
            logging.info(f"Read buffer after change: {[hex(x) for x in self.read_buffer]}")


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
        logging.info(f"Updating since I have an escape, bufer len: {len(self.read_buffer)}")
        self.update_read_buffer(timeout=0.3)
        logging.info(f"Update after  bufer len: {len(self.read_buffer)}")

        # if we get here, we have an escape.  We need to differentiate
        # between a lone escape and an escape sequence.  If the buffer
        # length is 1 OR the 2nd chacter isn't '[' then it's not an
        # escape sequence
        if len(self.read_buffer) == 1 or self.read_buffer[1] != 0x5b:
            return self.read_buffer.pop(0)

        # so it looks like a CSI.  update the buffer to catch anything 
        # that might be waiting
        self.update_read_buffer()
        logging.info(f"Updated since I have a csi, bufer len: {len(self.read_buffer)}")

        if len(self.read_buffer) < 3:
            # invalid escape...just return them.
            return self.read_buffer.pop(0)

        # so...the first few characters look like an escape.  Let's see
        # if they match anything I'm looking for.
        seq = (self.read_buffer.pop(0), self.read_buffer.pop(0), self.read_buffer.pop(0))
        logging.info(f"Sequence: {seq}")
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
        if self.write_handle.isatty():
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

            if self.in_write_sequence:
                if self.in_long_write:
                    logging.info(f"Continuing long sequence, with char {chr(char)}, {char:x}")
                    self.write_buffer.append(char)
                    if self.write_buffer[1] == 0x3d and len(self.write_buffer) == 4:
                        self.in_write_sequence = False
                        self.in_long_write = False
                        vt100_row = self.write_buffer[2] - 31
                        vt100_col = self.write_buffer[3] - 31
                        for c in f"\x1b[{vt100_row};{vt100_col}H":
                            self.write_handle.write(c)
                        self.write_handle.flush()
                        self.write_buffer = []
                        logging.info("Terminal: " + f"set cursor at row {vt100_row} column {vt100_col}")
                    elif self.write_buffer[1] == 0x42 and len(self.write_buffer) == 3:

                        self.in_write_sequence = False
                        self.in_long_write = False
                        attr = self.write_buffer[2]
                        out_bytes = []
                        match chr(attr):
                            case '0':
                                logging.debug(f"Terminal: Kaypro inverse on")
                                out_bytes  = [0x1b, 0x5b, 0x37, 0x6d]
                            case '1':
                                logging.debug(f"Terminal: Kaypro reduced intensity on")
                                out_bytes  = [0x1b, 0x5b, 0x32, 0x6d]
                            case '2':
                                logging.debug(f"Terminal: Kaypro blinking on")
                                out_bytes  = [0x1b, 0x5b, 0x35, 0x6d]
                            case '3':
                                logging.debug(f"Terminal: Kaypro underline on")
                                out_bytes  = [0x1b, 0x5b, 0x34, 0x6d]
                            case '4':
                                logging.debug(f"Terminal: Kaypro cursor hide")
                                out_bytes  = [0x1b, 0x5b, 0x3f, 0x32, 0x35, 0x6c]
                            case _:
                                logging.warning(f"Unknown character attribute to set: {attr}")
                                out_bytes = self.write_buffer
                        for c in out_bytes:
                            self.write_handle.write(chr(c))
                        self.write_handle.flush()
                        self.write_buffer = []
                    elif self.write_buffer[1] == 0x43 and len(self.write_buffer) == 3:
                        self.in_write_sequence = False
                        self.in_long_write = False
                        attr = self.write_buffer[2]
                        out_bytes = []
                        match chr(attr):
                            case '0':
                                logging.debug(f"Terminal: Kaypro inverse off")
                                out_bytes  = [0x1b, 0x5b, 0x32, 0x37, 0x6d]
                            case '1':
                                logging.debug(f"Terminal: Kaypro reduced intensity off")
                                out_bytes  = [0x1b, 0x5b, 0x32, 0x32, 0x6d]

                            case '2':
                                logging.debug(f"Terminal: Kaypro blinking off")
                                out_bytes  = [0x1b, 0x5b, 0x32, 0x35, 0x6d]

                            case '3':
                                logging.debug(f"Terminal: Kaypro underline off")
                                out_bytes  = [0x1b, 0x5b, 0x32, 0x34, 0x6d]
                            case '4':
                                logging.debug(f"Terminal: Kaypro cursor show")
                                out_bytes  = [0x1b, 0x5b, 0x3f, 0x32, 0x35, 0x68]
                            case _:
                                logging.warning(f"Unknown character attribute to clear: {attr}")
                                out_bytes = self.write_buffer
                        for c in out_bytes:
                            self.write_handle.write(chr(c))

                        self.write_handle.flush()
                        self.write_buffer = []
                else:
                    match char:
                        case 0x54:
                            # ADM-3A+ clear to end of line
                            bytelist = [0x1b, 0x5b, 0x4b]
                            self.in_write_sequence = False
                            logging.info("Terminal: " + f"ADM-3A+ clear to end of line")
                        case 0x59:
                            # ADM-3A+ clear to end of screen
                            bytelist = [0x1b, 0x5b, 0x4c]
                            self.in_write_sequence = False
                            logging.info("Terminal: " + f"ADM-3A+ clear to end of screen")
                        case 0x3d | 0x42 | 0x43:
                            # starting a longer write sequence
                            self.in_long_write = True
                            self.write_buffer.append(char)
                        case 0x43:
                            # kaypro: video attribute disable
                            logging.info("Terminal: " + "start of attribute off")
                            self.in_long_write = True
                            self.write_buffer.append(char)
                        case _:
                            # don't know what this is reset everything
                            logging.info("Terminal: " + f"Invalid second escape character: {char:x}")
                            bytelist = [0x1b, char]
                            self.in_write_sequence = False
                    if not self.in_write_sequence:
                        for c in bytelist:
                            self.write_handle.write(chr(c))
                        self.in_write_sequence = False
                        self.in_long_write = False
                        self.write_handle.flush()                                
            else:    
                bytelist = []
                match char:
                    case 0x07:
                        logging.info("Terminal: " + "bell")
                        bytelist = [0x07]
                    case 0x08:
                        logging.info("Terminal: " + "left")
                        bytelist = [0x1b, 0x5b, 0x44]
                    case 0x0a:
                        #bytelist = [0x1b, 0x5b, 0x42]
                        bytelist = [0x0a]                    
                    case 0x0b:
                        logging.info("Terminal: " + "up")
                        bytelist = [0x1b, 0x5b, 0x41]
                    case 0x0c:
                        logging.info("Terminal: " + "right")
                        bytelist = [0x1b, 0x5b, 0x43]
                    case 0x0d:
                        bytelist = [0x0d]
                    case 0x0e:
                        logging.info("Terminal: " + "unlock keyboard")
                        bytelist = [0x1b, 0x5b, 0x32, 0x6c]
                    case 0x0f:
                        logging.info("Terminal: " + "lock keyboard")
                        bytelist = [0x1b, 0x5b, 0x32, 0x68]
                    case 0x18:
                        # kaypro:  clear to end of line
                        logging.info("Terminal: " + "kaypro: clear to end of line")
                        bytelist = [0x1b, 0x5b, 0x4b]
                    case 0x1a:
                        logging.info("Terminal: " + "clear screen and home")
                        bytelist = [0x1b, 0x5b, 0x32, 0x4a, 0x1b, 0x5b, 0x48]
                    case 0x1b:
                        # start a write sequence
                        self.in_write_sequence = True
                        self.in_long_write = False
                        self.write_buffer = [0x1b]
                    case 0x1e:
                        logging.info("Terminal: " + "cursor home")
                        bytelist = [0x1b, 0x5b, 0x48]
    #Direct Cursor Address	ESC = R C	 1B 3D <R> <C>	ESC [ <row> ; <col> H	1B 5B ... 3B ... 48

                    case _:
                        if char not in (13, 10) and char < 32:
                            logging.info(f"Writing character {char:x}")
                        bytelist.append(char)
                #logging.info(f"Input: {char:x} => output: {[hex(x) for x in bytelist]}")
                for c in bytelist:
                    self.write_handle.write(chr(c))
                self.write_handle.flush()
        else:
            self.write_handle.write(chr(char))
            self.write_handle.flush()



