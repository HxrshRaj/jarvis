def add(a, b):
    return a + b


def average(values):
    if not values:
        raise ValueError("average of nothing")
    return sum(values) / len(values)
