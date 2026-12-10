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

# rows of Simu5G's tests/fingerprint/simulations.csv at Simu5G 524f22705, in the order and the bytes of the file: the
# header line, the channel-model configs in their order (InH, UMi, UMa, RMa), the runs 5 and 12, and tags of one and
# of two words
SIMU5G_SIMULATIONS_CSV_SLICE = """\
# workingdir,                            args,                                             simtimelimit,     fingerprint,                   expected result, tags
/showcases/nr/standalone/,               -f omnetpp.ini -c Standalone -r 0,                      5s,         3f10-6508/tplx;7f48-adce/tilx;0b51-515e/~tNl;7ef2-9c61/sz, PASS, radio
/showcases/nr/standalone/,               -f omnetpp.ini -c VoIP-DL -r 0,                         5s,         6fbe-082d/tplx;1ceb-0ee1/tilx;d2b2-c4b8/~tNl;ec52-f4fc/sz, PASS, radio
/showcases/nr/standalone/,               -f omnetpp.ini -c VoIP-UL -r 0,                         5s,         fde4-4115/tplx;c65c-e3d1/tilx;d4c9-9faa/~tNl;8dbb-5f33/sz, PASS, radio
/simulations/channelmodel/,              -f omnetpp.ini -c InH-38901 -r 0,               20s,        d889-4918/tplx;7e9f-a18d/tilx;22f5-e4da/~tNl;25c4-6e96/sz, PASS, radio propagation
/simulations/channelmodel/,              -f omnetpp.ini -c UMi-38901 -r 0,               20s,        aae6-4b1f/tplx;7d36-8977/tilx;5cbf-de75/~tNl;127e-0a42/sz, PASS, radio propagation
/simulations/channelmodel/,              -f omnetpp.ini -c UMa-38901 -r 0,               20s,        6a5e-ecc5/tplx;c989-faac/tilx;6b34-374e/~tNl;4752-8164/sz, PASS, radio propagation
/simulations/channelmodel/,              -f omnetpp.ini -c RMa-38901 -r 0,               20s,        48f5-4608/tplx;3982-f3fc/tilx;4291-a9aa/~tNl;0157-ac54/sz, PASS, radio propagation
/simulations/lte/demo/,                  -f omnetpp.ini -c CBR-DL -r 5,                          5s,         8d38-7a48/tplx;4cff-a1a3/tilx;5f07-0114/~tNl;15d6-09f3/sz, PASS, radio
/simulations/lte/demo/,                  -f omnetpp.ini -c CBR-UL -r 5,                          5s,         aba6-0661/tplx;8074-9ab1/tilx;10d1-f979/~tNl;17fe-a955/sz, PASS, radio
/simulations/lte/demo/,                  -f omnetpp.ini -c SchedulersTest -r 12,                 5s,         e795-70ca/tplx;37d1-dc95/tilx;2c5f-7b65/~tNl;e803-11cd/sz, PASS, radio
"""

# rows of Simu5G's tests/fingerprint/simulations_d2d.csv at Simu5G 524f22705: the header line, lte/d2d_multicast and
# lte/d2d_multihop before lte/d2d, the MultihopD2D rows with --warmup-period=0s, and a run 1 with three tags
SIMU5G_SIMULATIONS_D2D_CSV_SLICE = """\
# workingdir,                            args,                                             simtimelimit,     fingerprint,                   expected result, tags
/simulations/lte/d2d_multicast/,         -f omnetpp.ini -c checkMulticastRange -r 0,             5s,         97c3-80f1/tplx;9d3b-ef06/tilx;5bf5-b6aa/~tNl;39a4-4f76/sz, PASS, radio nofading
/simulations/lte/d2d_multicast/,         -f omnetpp.ini -c D2DMulticast-1to2 -r 0,               5s,         7dcd-3b3e/tplx;5b49-64e7/tilx;f2cf-23bc/~tNl;87eb-344b/sz, PASS, radio
/simulations/lte/d2d_multicast/,         -f omnetpp.ini -c D2DMulticast-1toM -r 0,               5s,         9f57-9e77/tplx;9d4a-6890/tilx;2396-3f67/~tNl;823c-d5d2/sz, PASS, radio nofading
/simulations/lte/d2d_multihop/,          -f omnetpp.ini -c MultihopD2D -r 0 --warmup-period=0s,  1.5s,         9f17-605d/tplx;38a7-1d23/tilx;79d7-72ec/~tNl;b0ab-80ed/sz, PASS, radio
/simulations/lte/d2d_multihop/,          -f omnetpp.ini -c MultihopD2D-rangeCheck -r 0 --warmup-period=0s, 1.5s,         a4e1-362a/tplx;791b-f4cd/tilx;55cc-d8bb/~tNl;7787-0ae7/sz, PASS, radio nofading
/simulations/lte/d2d_multihop/,          -f omnetpp.ini -c MultihopD2D-rangeCheckTrickle -r 0 --warmup-period=0s, 1.5s,         3822-e954/tplx;31a8-a86f/tilx;deaf-c4ed/~tNl;08a3-bc6b/sz, PASS, radio nofading
/simulations/lte/d2d/,                   -f omnetpp.ini -c MultiplePairs-TCP-D2D -r 0,           5s,         f707-c224/tplx;7824-7960/tilx;f371-4ed7/~tNl;d3b0-1b93/sz, PASS, radio
/simulations/nr/test_numerology/,        -f omnetpp.ini -c MultiCell-CBR-DL -r 1,               20s,         ee12-23b9/tplx;0ca6-6ee9/tilx;0d74-c1fe/~tNl;e30d-d937/sz, PASS, radio interference multicarrier
"""

# Simu5G's tests/fingerprint/with-veins.csv.off at Simu5G 524f22705, whole: a comment that tells why the file is off,
# a header line in other words than that of the other files, and rows without tags
WITH_VEINS_CSV_OFF = """\
# These simulations are currently excluded from fingerprint tests, because they require Veins.
# working directory, command line arguments, simulation time limit, fingerprint, expected result, tags
/simulations/LTE/cars/,              -f omnetpp.ini -c General -r 0,                5s,         0000-0000/tplx, PASS,
/simulations/LTE/cars/,              -f omnetpp.ini -c VoIP-UL -r 0,                5s,         0000-0000/tplx, PASS,
/simulations/LTE/cars/,              -f omnetpp.ini -c VoIP-DL -r 0,                5s,         0000-0000/tplx, PASS,
/simulations/LTE/cars/,              -f omnetpp.ini -c VoIP-D2D -r 0,               5s,         0000-0000/tplx, PASS,
/simulations/LTE/cars/,              -f omnetpp.ini -c D2DMulticast -r 0,           5s,         0000-0000/tplx, PASS,
/simulations/NR/cars/,               -f omnetpp.ini -c General -r 0,                5s,         0000-0000/tplx, PASS,
/simulations/NR/cars/,               -f omnetpp.ini -c VoIP-UL -r 0,                5s,         0000-0000/tplx, PASS,
/simulations/NR/cars/,               -f omnetpp.ini -c VoIP-DL -r 0,                5s,         0000-0000/tplx, PASS,
/simulations/NR/cars/,               -f omnetpp.ini -c VoIP-D2D -r 0,               5s,         0000-0000/tplx, PASS,
/simulations/NR/cars/,               -f omnetpp.ini -c D2DMulticast -r 0,           5s,         0000-0000/tplx, PASS,

"""
