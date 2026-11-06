def divide(a, b):
    if b == 0:
        raise ValueError('b must not be zero')
    return a / b


def average(values):
    return sum(values) / len(values)
