import select
import sys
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

        



    def raw_mode(self):    
        if self.read_handle is not None and self.read_handle.isatty() and not self.raw:
            tty.setraw(self.read_handle.fileno())
            self.raw = True

    def cooked_mode(self):
        if self.read_handle is not None and self.read_handle.isatty() and self.raw:
            termios.tcsetattr(self.read_handle.fileno(), termios.TCSANOW, self.original_terminal)
            self.raw = False        

    def status(self) -> int:
        if self.read_handle is None:
            return 0
        
        s = select.select([self.read_handle.fileno()], [], [], 0)
        if not len(s[0]):
            return 0
        else:
            return 0xff

    def read(self) -> int:
        if self.read_handle is None:
            return 0
        x = self.read_handle.read(1)
        return ord(x)

    def write(self, char: int):
        if self.write_handle is None:
            return
        self.write_handle.write(chr(char))
        self.write_handle.flush()