from datetime import date, timedelta
from random import Random


def registry():
    rng = Random(5492)
    specialties = ("Emergency medicine", "Cardiology", "Anaesthesia", "Paediatrics")
    for i in range(10):
        yield "hospitals", (f"HFR{i+1:03}", f"Synthetic Hospital {i+1}", "2099-12-31")
    for i in range(100):
        doctor = f"DR{10001+i}"
        yield "doctors", (doctor, f"Dr Synthetic {i+1}", specialties[i % 4],
                          i == 98, "2020-01-01" if i == 99 else "2099-12-31")
        for offset in range(2 if i % 3 == 0 else 1):
            yield "affiliations", (doctor, f"HFR{(i+offset)%10+1:03}")
    for i in range(1, 1001):
        patient = f"ABHA{i:06}"
        dob = date(1940, 1, 1) + timedelta(days=rng.randrange(30000))
        yield "patients", (patient, f"Synthetic Patient {i}", dob, f"sim:{i:06}")
        yield "scan_indices", (i, patient)
        for finger in ("left_index", "right_index"):
            yield "biometrics", (patient, finger, [rng.random() for _ in range(16)])
