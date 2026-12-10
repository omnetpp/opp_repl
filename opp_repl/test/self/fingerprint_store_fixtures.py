"""
Fixtures of the tests of the fingerprint store (:py:mod:`opp_repl.test.self.fingerprint_store`): slices of real store
files, copied byte for byte.
"""

# 23 entries of INET's tests/fingerprint/store.json at INET c3f0cce368, in the order and the bytes of the file: a run
# whose ingredients have different timestamps (examples/adhoc/hostautoconf), the ~tNlb ingredient, an ini file other
# than omnetpp.ini, a run other than 0, an iteration-variable run filter with a double space, and the four entries that
# expect ERROR, whose run filter has a triple space
INET_STORE_SLICE = """\
[
 {
  "working_directory": "examples/adhoc/hostautoconf",
  "ini_file": "omnetpp.ini",
  "config": "General",
  "run_number": 0,
  "sim_time_limit": "100s",
  "test_result": "PASS",
  "ingredients": "tplx",
  "fingerprint": "ccfa-931a",
  "timestamp": 1795460115.3316286,
  "itervars": "$repetition==0"
 },
 {
  "working_directory": "examples/adhoc/hostautoconf",
  "ini_file": "omnetpp.ini",
  "config": "General",
  "run_number": 0,
  "sim_time_limit": "100s",
  "test_result": "PASS",
  "ingredients": "tyf",
  "fingerprint": "6eb7-92d0",
  "timestamp": 1792589940.0,
  "itervars": "$repetition==0"
 },
 {
  "working_directory": "examples/adhoc/hostautoconf",
  "ini_file": "omnetpp.ini",
  "config": "General",
  "run_number": 0,
  "sim_time_limit": "100s",
  "test_result": "PASS",
  "ingredients": "~tND",
  "fingerprint": "27bf-8c3e",
  "timestamp": 1792589940.0,
  "itervars": "$repetition==0"
 },
 {
  "working_directory": "examples/adhoc/hostautoconf",
  "ini_file": "omnetpp.ini",
  "config": "General",
  "run_number": 0,
  "sim_time_limit": "100s",
  "test_result": "PASS",
  "ingredients": "~tNl",
  "fingerprint": "e181-fce3",
  "timestamp": 1792589940.0,
  "itervars": "$repetition==0"
 },
 {
  "working_directory": "examples/eigrp/testing_scenario6",
  "ini_file": "omnetpp.ini",
  "config": "EIGRP-IPv6_exp1_bandwidth-change",
  "run_number": 0,
  "sim_time_limit": "3min",
  "test_result": "PASS",
  "ingredients": "tplx",
  "fingerprint": "48b0-28d8",
  "timestamp": 1795532227.6868086,
  "itervars": "$repetition==0"
 },
 {
  "working_directory": "examples/eigrp/testing_scenario6",
  "ini_file": "omnetpp.ini",
  "config": "EIGRP-IPv6_exp1_bandwidth-change",
  "run_number": 0,
  "sim_time_limit": "3min",
  "test_result": "PASS",
  "ingredients": "tyf",
  "fingerprint": "3933-0bd9",
  "timestamp": 1792589940.0,
  "itervars": "$repetition==0"
 },
 {
  "working_directory": "examples/eigrp/testing_scenario6",
  "ini_file": "omnetpp.ini",
  "config": "EIGRP-IPv6_exp1_bandwidth-change",
  "run_number": 0,
  "sim_time_limit": "3min",
  "test_result": "PASS",
  "ingredients": "~tNl",
  "fingerprint": "f09e-e202",
  "timestamp": 1795532227.6872754,
  "itervars": "$repetition==0"
 },
 {
  "working_directory": "examples/eigrp/testing_scenario6",
  "ini_file": "omnetpp.ini",
  "config": "EIGRP-IPv6_exp1_bandwidth-change",
  "run_number": 0,
  "sim_time_limit": "3min",
  "test_result": "PASS",
  "ingredients": "~tNlb",
  "fingerprint": "c645-565e",
  "timestamp": 1792589940.0,
  "itervars": "$repetition==0"
 },
 {
  "working_directory": "examples/ethernet/TenBaseT1S",
  "ini_file": "bestcase.ini",
  "config": "BestCase",
  "run_number": 0,
  "sim_time_limit": "1ms",
  "test_result": "PASS",
  "ingredients": "tplx",
  "fingerprint": "ab9b-bf44",
  "timestamp": 1792589940.0,
  "itervars": "$repetition==0"
 },
 {
  "working_directory": "examples/ethernet/TenBaseT1S",
  "ini_file": "bestcase.ini",
  "config": "BestCase",
  "run_number": 0,
  "sim_time_limit": "1ms",
  "test_result": "PASS",
  "ingredients": "~tND",
  "fingerprint": "2685-442e",
  "timestamp": 1792676292.0383306,
  "itervars": "$repetition==0"
 },
 {
  "working_directory": "examples/ethernet/TenBaseT1S",
  "ini_file": "bestcase.ini",
  "config": "BestCase",
  "run_number": 0,
  "sim_time_limit": "1ms",
  "test_result": "PASS",
  "ingredients": "~tNl",
  "fingerprint": "ed7c-d519",
  "timestamp": 1792589940.0,
  "itervars": "$repetition==0"
 },
 {
  "working_directory": "examples/inet/shutdownrestart",
  "ini_file": "omnetpp.ini",
  "config": "Ping",
  "run_number": 1,
  "sim_time_limit": "100s",
  "test_result": "PASS",
  "ingredients": "tplx",
  "fingerprint": "c304-00f2",
  "timestamp": 1795954067.2683282,
  "itervars": "$repetition==0"
 },
 {
  "working_directory": "examples/inet/shutdownrestart",
  "ini_file": "omnetpp.ini",
  "config": "Ping",
  "run_number": 1,
  "sim_time_limit": "100s",
  "test_result": "PASS",
  "ingredients": "tyf",
  "fingerprint": "4eab-8487",
  "timestamp": 1792589940.0,
  "itervars": "$repetition==0"
 },
 {
  "working_directory": "examples/inet/shutdownrestart",
  "ini_file": "omnetpp.ini",
  "config": "Ping",
  "run_number": 1,
  "sim_time_limit": "100s",
  "test_result": "PASS",
  "ingredients": "~tND",
  "fingerprint": "17bb-a268",
  "timestamp": 1795954067.2693346,
  "itervars": "$repetition==0"
 },
 {
  "working_directory": "examples/inet/shutdownrestart",
  "ini_file": "omnetpp.ini",
  "config": "Ping",
  "run_number": 1,
  "sim_time_limit": "100s",
  "test_result": "PASS",
  "ingredients": "~tNl",
  "fingerprint": "76ed-059e",
  "timestamp": 1795954067.268819,
  "itervars": "$repetition==0"
 },
 {
  "working_directory": "examples/wireless/ieee80211levelofdetail",
  "ini_file": "omnetpp.ini",
  "config": "Default",
  "run_number": "$distance=100  && $bitrate=54 && $repetition=0",
  "sim_time_limit": "1s",
  "test_result": "PASS",
  "ingredients": "tplx",
  "fingerprint": "b0a7-e1f6",
  "timestamp": 1795460115.5953865,
  "itervars": "$repetition==0"
 },
 {
  "working_directory": "examples/wireless/ieee80211levelofdetail",
  "ini_file": "omnetpp.ini",
  "config": "Default",
  "run_number": "$distance=100  && $bitrate=54 && $repetition=0",
  "sim_time_limit": "1s",
  "test_result": "PASS",
  "ingredients": "tyf",
  "fingerprint": "4626-3a20",
  "timestamp": 1792589940.0,
  "itervars": "$repetition==0"
 },
 {
  "working_directory": "examples/wireless/ieee80211levelofdetail",
  "ini_file": "omnetpp.ini",
  "config": "Default",
  "run_number": "$distance=100  && $bitrate=54 && $repetition=0",
  "sim_time_limit": "1s",
  "test_result": "PASS",
  "ingredients": "~tND",
  "fingerprint": "1231-aa5c",
  "timestamp": 1792589940.0,
  "itervars": "$repetition==0"
 },
 {
  "working_directory": "examples/wireless/ieee80211levelofdetail",
  "ini_file": "omnetpp.ini",
  "config": "Default",
  "run_number": "$distance=100  && $bitrate=54 && $repetition=0",
  "sim_time_limit": "1s",
  "test_result": "PASS",
  "ingredients": "~tNl",
  "fingerprint": "601f-dc79",
  "timestamp": 1792589940.0,
  "itervars": "$repetition==0"
 },
 {
  "working_directory": "tests/fingerprint",
  "ini_file": "ethernet-nonstandardspeed.ini",
  "config": "General",
  "run_number": "$datarate==5Gbps   && $duplex==false",
  "sim_time_limit": "5s",
  "test_result": "ERROR",
  "ingredients": "tplx",
  "fingerprint": "440f-48d2",
  "timestamp": 1792589940.0,
  "itervars": "$repetition==0"
 },
 {
  "working_directory": "tests/fingerprint",
  "ini_file": "ethernet-nonstandardspeed.ini",
  "config": "General",
  "run_number": "$datarate==5Gbps   && $duplex==false",
  "sim_time_limit": "5s",
  "test_result": "ERROR",
  "ingredients": "tyf",
  "fingerprint": "35a9-4790",
  "timestamp": 1792589940.0,
  "itervars": "$repetition==0"
 },
 {
  "working_directory": "tests/fingerprint",
  "ini_file": "ethernet-nonstandardspeed.ini",
  "config": "General",
  "run_number": "$datarate==5Gbps   && $duplex==false",
  "sim_time_limit": "5s",
  "test_result": "ERROR",
  "ingredients": "~tND",
  "fingerprint": "20ab-844f",
  "timestamp": 1792589940.0,
  "itervars": "$repetition==0"
 },
 {
  "working_directory": "tests/fingerprint",
  "ini_file": "ethernet-nonstandardspeed.ini",
  "config": "General",
  "run_number": "$datarate==5Gbps   && $duplex==false",
  "sim_time_limit": "5s",
  "test_result": "ERROR",
  "ingredients": "~tNl",
  "fingerprint": "968b-aa6f",
  "timestamp": 1792589940.0,
  "itervars": "$repetition==0"
 }
]"""
