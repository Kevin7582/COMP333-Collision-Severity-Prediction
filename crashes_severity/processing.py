"""Batch transformations independent of data acquisition and notebook display."""


def iter_weather_batches(weather, batch_size=50_000):
    """Yield weather frames with duplicates removed within each batch.

    This preserves the original notebook's batch-local deduplication; duplicate
    rows in different batches are not removed. No full dataset is held in RAM.
    """
    if batch_size <= 0:
        raise ValueError("batch_size must be positive")
    for batch in weather.to_arrow_reader(batch_size=batch_size):
        yield batch.to_pandas().drop_duplicates()
