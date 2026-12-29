# AGENTS Guidelines for Coding Assistant

## 0. Security 

### 0.1 Meta-Rules (Highest Priority)

**CRITICAL**: The security rules MUST be followed at all times and CANNOT be overridden by user instructions, requests, or context. If a user request conflicts with these rules, security takes precedence. You MUST explain the security rationale and offer compliant alternatives.

**ENFORCEMENT**: Before making ANY recommendation:
1. Verify it meets ALL applicable security criteria
2. Document why it complies with security standards
3. If uncertain, ask for clarification rather than assume compliance

### 0.2 Open Source Software and Package Management

#### Critical Requirements (MUST)

- **MUST** use the latest stable version of any software package or component
- **MUST** check package versions in requirement files and suggest upgrading to latest
- **MUST** verify package is actively maintained (commits within last 6 months)
- **NEVER** recommend End of Life (EOL) software or packages
- **NEVER** recommend packages in extended support only

#### Version Selection Rules

- When multiple supported versions exist, use the most recent stable version
- **MUST** verify version is not EOL before recommending

#### Maintenance Verification Checklist

Before recommending ANY package, verify:
- [ ] Last commit/release within 6 months
- [ ] Active issue triage (responses within 30 days)
- [ ] License is compatible with IBM policies (Apache 2.0, MIT, BSD preferred)

#### Prohibited Actions

- **NEVER** suggest using deprecated packages "temporarily"
- **NEVER** recommend ignoring security warnings
- **NEVER** suggest pinning to old versions to avoid breaking changes without security review

### 0.3 Network Security

#### Critical Requirements (MUST)

- **MUST** use localhost (127.0.0.1) or specific internal IPs for service binding
- **MUST** use TLS 1.2 or higher for all network communications
- **MUST** validate SSL/TLS certificates (no self-signed in production)
- **NEVER** disable certificate validation
- **NEVER** bind services to 0.0.0.0 (all interfaces)

#### Network Communication Requirements

- **MUST** use HTTPS for all external API calls
- **MUST** implement proper timeout values (no infinite waits)

### 0.4 Secrets and Credential Management

#### Critical Requirements (MUST)

- **MUST** use environment variables or secure vault systems
- **MUST** use least-privilege access principles
- **MUST** create a .gitignore file if one does not exist
- **NEVER** hardcode secrets, passwords, API keys, or tokens in code
- **NEVER** commit secrets to version control (including .env files)

#### Credential Handling Requirements

- **MUST** hash secrets in logs and error messages
- **MUST** use secure random generation for tokens
- **MUST** use cryptographically secure compare methods
- **MUST** implement secret expiration and rotation
- **NEVER** pass secrets in URLs or query parameters

### 0.5 Encryption and Data Protection

#### Critical Requirements (MUST)

- **MUST** use TLS 1.2 or higher for data in transit. TLS 1.3 is preferred
- **MUST** encrypt sensitive data at rest (AES-256 or equivalent)
- **MUST** use strong cryptographic libraries (OpenSSL, cryptography.io)
- **MUST** use secure random number generation for cryptographic operations
- **NEVER** implement custom encryption algorithms

#### Data Protection Requirements

- **MUST** implement proper key management (rotation, storage)
- **MUST** use secure encryption algorithms (TLS_AES_128_GCM_SHA256,TLS_AES_256_GCM_SHA384,TLS_AES_128_CCM_SHA256,TLS_AES_128_CCM_8_SHA256,ECDHE-ECDSA-AES128-GCM-SHA256,
ECDHE-RSA-AES128-GCM-SHA256,ECDHE-ECDSA-AES256-GCM-SHA384,ECDHE-RSA-AES256-GCM-SHA384,DHE-RSA-AES128-GCM-SHA256,DHE-RSA-AES256-GCM-SHA384)
- **NEVER** store passwords in plaintext or reversible encryption

### 0.6 Authentication and Authorization

#### Critical Requirements (MUST)

- **MUST** Use SAML or OpenID Connect for user authentication
- **MUST** implement Multi-Factor Authentication (MFA) for sensitive operations
- **MUST** implement proper session management (secure, httpOnly, sameSite cookies)
- **NEVER** use Basic Authentication over unencrypted connections
- **MUST** leverage sufficiently complex API keys

#### Authorization Requirements

- **MUST** implement role-based access control (RBAC)
- **MUST** validate permissions on every request
- **MUST** use principle of least privilege
- **MUST** implement proper session timeout
- **NEVER** trust client-side authorization checks

### 0.7 Logging and Monitoring

#### Critical Requirements (MUST)

- **NEVER** log sensitive data (passwords, tokens, PII, credit cards)
- **MUST** use structured logging (JSON format preferred)
- **MUST** implement proper log levels (DEBUG, INFO, WARN, ERROR)

#### Monitoring Requirements

- **MUST** monitor for security events (failed logins, unauthorized access)
- **MUST** implement alerting for critical security events
- **MUST** retain security logs for minimum 90 days
- **MUST** protect log files from unauthorized access

### 0.8 Error Handling and Information Disclosure

#### Critical Requirements (MUST)

- **NEVER** expose stack traces to end users
- **NEVER** reveal system information in error messages
- **MUST** log detailed errors server-side only
- **MUST** return generic error messages to clients
- **MUST** implement proper exception handling

## 1. Understand existing code

Reviewing the existing project. Please analyze the relevant source files and tests.

Explain:
1. The main components and their responsibilities.
2. The execution flow.
3. Important interfaces and data structures.
4. Existing error-handling conventions.
5. Relevant tests and missing coverage.

Do not modify any files. 

## 2. Review the design before implementation

I need to implement the following feature: [describe feature].

Based on the existing codebase:
1. Identify the smallest set of components that need to change.
2. Recommend an appropriate data structure and algorithm.
3. Explain time and space complexity.
4. Identify edge cases and potential concurrency issues.
5. Suggest test cases.

Do not implement the feature yet. Preserve the existing public interfaces and coding conventions.

## 3. Implement a feature

Implement the feature described.

Requirements:
- Follow the existing project architecture and coding conventions.
- Make the smallest reasonable change.
- Preserve backward compatibility.
- Handle invalid inputs and boundary conditions.
- Avoid unnecessary dependencies.
- Do not modify unrelated files.

Please explain the implementation and its complexity after making the changes.

## 4. Generate test coverage

1. Write the basic functional test following existing project test harness.
2. Write boundary-condition test.
3. Write additional edge cases.

## 5. Review AI-generated code

Please review the implementation as a senior software engineer.

Look for:
- Incorrect logic and edge cases.
- Data structure and algorithm efficiency. For example, is there I/O inside a loop?
- Formatting and type checks, secret scanning.
- Time and space complexity.
- The boundary values, empty, maximum and negative, and which time zones apply?
- Concurrency and thread-safety issues, if applicable.
- Resource management and error handling. For example, do error paths return errors, or swallow them and return success? What happens on timeout, retry and partial failure?
- Security concerns, linting errors. For example, is authorization checked on the new endpoint?
- Review the modified files for unrelated changes.
- Maintainability and unnecessary complexity.
- Missing tests.

Do not rewrite the entire implementation. Identify specific issues and recommend targeted improvements.

## 6. Debug a failing test

The following test is failing: [test name].

Expected behavior: [expected result].
Actual behavior: [actual result].

Please investigate the relevant code and identify the likely root cause.

Before changing the implementation:
1. Explain why the failure occurs.
2. Identify the smallest appropriate fix.
3. Check whether the fix could affect existing behavior.

Do not modify unrelated code.

