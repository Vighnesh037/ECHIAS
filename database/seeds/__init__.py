SCENARIOS = ("accident", "unconscious", "cardiac", "respiratory", "allergy",
             "poisoning", "pregnancy", "other")


def operations():
    yield "accounts", ("ADMIN01", "super_admin", None, None)
    for i in range(100):
        yield "accounts", (f"DR{10001+i}", "doctor", None, None)
    yield "login_state", ("ADMIN01", 0, None, -1)
    for i in range(100):
        yield "login_state", (f"DR{10001+i}", 0, None, -1)
    for i in range(56):
        yield "test_scenarios", (i+1, SCENARIOS[i % 8], f"ABHA{i+1:06}",
                                 f"DR{10001+i}", f"HFR{i%10+1:03}")
