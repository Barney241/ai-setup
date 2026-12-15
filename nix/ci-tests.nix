{ callPackage, runCommand, python3 }:

runCommand "ai-setup-ci-tests" {
  nativeBuildInputs = [ python3 ];
  AI_SETUP_TEST_CI = "${callPackage ./ci.nix { }}/bin/ai-setup-ci";
} ''
  mkdir bin tests
  cp ${../bin/ai-setup-ci} bin/ai-setup-ci
  cp ${../tests/test_ci.py} tests/test_ci.py
  cp ${../tests/test_ci_admission.py} tests/test_ci_admission.py
  python3 -m unittest -v tests.test_ci.ParityTests tests.test_ci_admission
  touch $out
''
