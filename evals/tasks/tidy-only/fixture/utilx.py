import os
import sys
from datetime import datetime


def pad(n):
    if n < 10:
        return "0" + str(n)
    return str(n)


def stamp(y, m, d):
    return str(y) + "-" + pad(m) + "-" + pad(d)


def unused_helper():
    return os.path.join(sys.prefix, "x")
