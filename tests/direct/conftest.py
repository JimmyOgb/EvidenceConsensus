import json


def mock_sources(direct_vm, pages):
    for url, body in pages.items():
        direct_vm.mock_web(url.replace(".", r"\."), {"status": 200, "body": body})


def mock_evaluation(direct_vm, result):
    direct_vm.mock_llm(r".*Evaluate the claim against every supplied source.*", json.dumps(result))
