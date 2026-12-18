from research.drawerrr.kaggle import backends


def test_fit_specs_thins_evenly_and_keeps_all_when_it_fits():
    specs = [{"i": i} for i in range(100)]
    assert backends.fit_specs(specs, 5, 10) == specs
    kept = backends.fit_specs(specs, 20, 10)
    assert 45 <= len(kept) <= 55 and kept[0] == specs[0]
