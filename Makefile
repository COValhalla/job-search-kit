.PHONY: pdf pdf-tailored pdf-all clean check list-jobs test privacy update

PYTHON := .venv/bin
RENDERC := $(PYTHON)/rendercv

# Each person's resumes live in their own folder, people/<PERSON>/. With one folder in people/,
# that person is used; otherwise name one: make pdf PERSON=<name>.
PEOPLE := $(notdir $(patsubst %/,%,$(dir $(wildcard people/*/settings.json))))
PERSON ?= $(if $(filter 1,$(words $(PEOPLE))),$(PEOPLE))
HOME_DIR = people/$(PERSON)

define need_person
	@if [ -z "$(PERSON)" ] || [ ! -f "$(HOME_DIR)/settings.json" ]; then \
		echo "Name the person: PERSON=<name> (people/ holds: $(PEOPLE))"; \
		exit 1; \
	fi
endef

# Default: render the person's master resume, people/<PERSON>/cv.yaml
pdf:
	$(need_person)
	$(RENDERC) render "$(HOME_DIR)/cv.yaml"

# Render a tailored resume: make pdf-tailored JOB=stripe_pm (and PERSON=<name> with two people)
# Expects people/<PERSON>/jobs/<JOB>/cv.yaml to exist. Everything stays in the job's folder:
#   people/<PERSON>/jobs/<JOB>/<Name>_CV.pdf  <- the PDF, kept on this Mac (people/ is never committed)
#   people/<PERSON>/jobs/<JOB>/output/        <- Typst, Markdown, HTML, page images (gitignored)
# RenderCV resolves both paths relative to the cv.yaml and names the PDF
# from the name in the resume.
pdf-tailored:
	$(need_person)
	@if [ -z "$(JOB)" ]; then \
		echo "Usage: make pdf-tailored JOB=<job_name> [PERSON=<name>]"; \
		echo "  Renders $(HOME_DIR)/jobs/<JOB>/cv.yaml -> $(HOME_DIR)/jobs/<JOB>/<Name>_CV.pdf"; \
		echo "  (previews go to $(HOME_DIR)/jobs/<JOB>/output/)"; \
		exit 1; \
	fi
	@if [ ! -f "$(HOME_DIR)/jobs/$(JOB)/cv.yaml" ]; then \
		echo "Error: $(HOME_DIR)/jobs/$(JOB)/cv.yaml not found"; \
		exit 1; \
	fi
	$(RENDERC) render "$(HOME_DIR)/jobs/$(JOB)/cv.yaml" --output-folder output --pdf-path NAME_IN_SNAKE_CASE_CV.pdf
	@echo "PDF: $(HOME_DIR)/jobs/$(JOB)/ (kept on this Mac, not committed)"

# Render every job of the person that has a tailored cv.yaml
pdf-all:
	$(need_person)
	@for dir in $(HOME_DIR)/jobs/*/; do \
		if [ -f "$${dir}cv.yaml" ]; then \
			$(MAKE) --no-print-directory pdf-tailored PERSON="$(PERSON)" JOB="$$(basename $$dir)" || exit 1; \
		fi; \
	done

# List the person's jobs with tailored cv.yaml files
list-jobs:
	$(need_person)
	@echo "Jobs with tailored resumes for $(PERSON):"
	@for dir in $(HOME_DIR)/jobs/*/; do \
		if [ -f "$${dir}cv.yaml" ]; then \
			echo "  $$(basename $$dir)"; \
		fi; \
	done

# Clean generated previews for everyone. Never removes a job's PDF.
clean:
	rm -rf rendercv_output/
	rm -rf output/
	@for dir in people/*/ people/*/jobs/*/; do \
		rm -rf "$${dir}output/" "$${dir}rendercv_output/"; \
	done

# Run every test module. Each one stands in for the mailbox, the keychain, the dialog and the scorer.
test:
	@fail=0; for t in finder/test_*.py setup/test_*.py; do \
		if python3 "$$t" >/dev/null 2>&1; then echo "ok    $$t"; else echo "FAIL  $$t"; fail=1; fi; \
	done; exit $$fail

# Check the shared project before it is published: no person's folder, no personal address or term.
privacy:
	python3 setup/privacy_check.py

# Bring this copy up to date with the shared project; people/ is left unchanged.
update:
	python3 setup/update.py

check:
	$(RENDERC) --help
