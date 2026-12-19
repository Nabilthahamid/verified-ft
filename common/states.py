"""Run and verdict states in one place. Only `reject` counts against the user."""
STRUCTURE_INVALID = "structure_invalid"          # refused before training: the project breaks the folder rules
ACCEPT = "accept"
REJECT = "reject"                                # two replays agree with each other and differ from the submission
UNSUPPORTED = "unsupported"                      # for example: the two replays differ (the code is not repeatable)
CHECKER_FAILED = "checker_failed"                # our replay crashed or timed out
ENVIRONMENT_MISMATCH = "environment_mismatch"    # the server's software changed since the lock
INCOMPLETE = "incomplete"                        # training did not end ok
