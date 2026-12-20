"""Choose the shell only for explicitly invoked, relocated controller fixtures."""
import os


def fixture_shell(env):
    busybox = os.environ.get('A2A_TEST_BUSYBOX')
    if busybox:
        env['ASH_STANDALONE'] = '1'
        return [busybox, 'sh']
    return ['/bin/sh']
