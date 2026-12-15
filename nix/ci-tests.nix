{ callPackage, runCommand, python3 }:

runCommand "ai-setup-ci-tests" {
  nativeBuildInputs = [ python3 ];
  AI_SETUP_TEST_CI = "${callPackage ./ci.nix { }}/bin/ai-setup-ci";
} ''
  mkdir bin tests
  cp ${../bin/ai-setup-ci} bin/ai-setup-ci
  cp ${../tests/test_ci.py} tests/test_ci.py
  cp ${../tests/test_ci_admission.py} tests/test_ci_admission.py
  cp ${../tests/test_ci_export.py} tests/test_ci_export.py
  mkdir -p tests/ci
  cp ${../tests/ci/runs.json} tests/ci/runs.json
  python3 -m unittest -v tests.test_ci.ParityTests tests.test_ci_admission tests.test_ci_export
  touch $out
''
