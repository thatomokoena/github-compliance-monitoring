## **Overview**

This technical assignment is designed for data engineer candidates. You will build a complete ETL pipeline that demonstrates your skills with our core technologies, engineering patterns and infrastructure.

### **Scenario**

Create a compliance monitoring system that analyzes GitHub pull request practices to ensure code review standards are met across an organization’s repositories.

## **Tech Stack**

- **Containerization:** Docker & docker-compose
- **Orchestration:** Apache Airflow 3.3.0
- **Data Processing:** Python, Pandas OR PySpark
- **Storage:** Local files (JSON/Parquet)
- **Output:** PostgreSQL DB in a container / (optional: in-memory DuckDB)

## **Assignment Requirements**

You will build an Airflow environment with a scheduled DAG containing three tasks.

### **1. Extract Task**

Create a Python script that fetches data from the public ORG repositories:

[https://github.com/home-assistant](https://github.com/home-assistant?utm_source=chatgpt.com)

#### **PR Metadata**

Extract the following information:

- Organization name
- Repository name
- Pull request number (`number`)
- Title (`title`)
- State (should be `"closed"`, confirm merge status)
- Merge timestamp (`merged_at`)
- Author login (`user.login`) and ID (`user.id`)
- Base branch (`base.ref`) and head branch (`head.ref`)

#### **Review Information**

- List of reviews (GET `/repos/{owner}/{repo}/pulls/{pull_number}/reviews`)
- Review state for each review (`APPROVED`, `CHANGES_REQUESTED`, `COMMENTED`)
- Number of approved reviews per PR

#### **Status Checks**

- Combined status for the commit (GET `/repos/{owner}/{repo}/commits/{ref}/status`)
- For each check run: name, conclusion (`success`, `failure`, etc.), and completed timestamp

#### **Associated Commits**

- Commit SHAs (GET `/repos/{owner}/{repo}/pulls/{pull_number}/commits`)
- Store commit count and commit author information

#### **Technical Requirements**

- Handle GitHub API pagination (PR list greater than 10,000 results).
- Respect API rate limits (`X-RateLimit-Remaining` headers).
- Use Python type hints.
- Implement error handling and logging.
- Save raw data to local JSON files.
- Save processed data to `.parquet` files.

#### **Bonus**

- Concurrent API calls for performance.
- Retry logic with exponential backoff.

### **2. Transform Task**

Using Pandas:

- Predefine the input using `json-schema` to determine field types. Read the extracted JSON files.
- Determine compliance status for each PR.
- Generate an output DataFrame with:

| Field                  | Description                             |
| ---------------------- | --------------------------------------- |
| `pr_number`            | Pull request identifier                 |
| `pr_title`             | Pull request title                      |
| `author`               | PR author username                      |
| `repository`           | Repository name                         |
| `merged_at`            | Merge timestamp                         |
| `code_review_passed`   | Boolean (at least one approved review)  |
| `status_checks_passed` | Boolean (all checks passed)             |
| `is_compliant`         | Boolean (both review and checks passed) |

#### **Validation Rules (Business Logic)**

- **Code review:** At least one approved review.
- **Status checks:** All required checks successful.
- **Summary statistics:**
  - Total PRs
  - Compliance rate
  - Violations by repository

### **3. Load Task**

- Initialise PostgreSQL container with a structured schema for the output table.
- Load data into the table on a dedicated Airflow task.

## **Deliverables**

### **1. Docker Environment**

- `docker-compose.yml` with Airflow 3.3.0.
- All dependencies configured.
- Airflow web UI accessible at [http://localhost:8080](http://localhost:8080?utm_source=chatgpt.com).

### **2. Airflow DAG**

- Scheduled daily at 12:00 AM.
- At least three tasks: `extract → transform → load`.
- Proper dependencies and error handling.
- Comprehensive logging.

### **3. Source Code**

- Clean, documented, typed Python code.
- Best practices applied.
- Unified error handling and logging.

### **4. Documentation**

- Environment setup instructions.
- Logging format and alerting details.
- Sample output files.
- Proper `README.md` file, detailed and thoroughly formatted.

## **Submission**

Provide:

1. Complete source code in a GitHub repository.
2. Working Docker environment.
3. `README.md` with setup instructions.
4. Sample output files (`.json`, `.parquet`).
5. Brief document explaining your approach.

## **Time Expectation**

**Estimated: Up to 3 days.**

### **Focus on**

- Clean, production-ready code.
- Data engineering best practices, OOP.
- API edge-case handling.
- Robust logging.
- Clear documentation.

## **AI Tool Usage**

AI coding tools are allowed and encouraged — they use them daily. What they are evaluating is how you direct and verify these tools, not whether you avoided them.

**You own every line.** In the follow-up call, they will pick parts of your code and ask you to explain the design decisions and failure modes.

"The model wrote it" isn't an answer.

### **Deliverable:&#x20;**`AI_USAGE.md`

A half-page is fine. It should cover:

- Tools/models used and in what role.
- Where AI did the heavy lifting vs. where you deliberately didn't use it.
- 2–3 verbatim prompts, including one you had to reframe.
- What you rejected or corrected:
  - Hallucinated GitHub API fields.
  - Wrong Airflow 3.x APIs.
  - Over-engineering.
- How you verified it works:
  - Tests.
  - Real API payloads.
  - DAG runs.
- Context you fed it:
  - API documentation.
  - `CLAUDE.md` / MCP servers.
  - Include the file if you wrote one.
Document any assumptions in your implementation.
