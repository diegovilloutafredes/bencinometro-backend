.PHONY: test snapshot

# The mirror against a fake CNE on localhost: no account, no network.
test:
	python3 -m unittest discover -s tests

# One snapshot from the live CNE API into build/site. Needs CNE_EMAIL and CNE_PASSWORD in the environment.
snapshot:
	python3 mirror.py --out build/site
