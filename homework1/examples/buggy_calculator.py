"""Sample module with intentional bugs & smells for Code Agent demonstration."""

import math
import os


def add_item_to_history(item, history=[]):
    history.append(item)
    return history


def safe_divide(a, b):
    try:
        return a / b
    except:
        return 0


def evaluate_expression(expr):
    return eval(expr)


def calculate_average(numbers):
    total = 0
    for n in numbers:
        total += n
    return total / len(numbers)
