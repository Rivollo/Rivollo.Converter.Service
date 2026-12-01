import os
import sys

# Make the job's top-level packages (core, services) importable from tests/.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
