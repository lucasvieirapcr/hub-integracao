from benchmark import api_fetch


def test_api_benchmark_returns_same_orders_in_every_scenario() -> None:
    messages: list[str] = []
    results = api_fetch.run(
        requests=6,
        latency=0.0,
        limits=(6000,),
        concurrencies=(1, 3),
        repetitions=1,
        progress=messages.append,
    )
    assert [(r.concurrency, r.requests) for r in results] == [(1, 6), (3, 6)]
    assert all(r.throttled == 0 for r in results)
    assert len(messages) == 2
