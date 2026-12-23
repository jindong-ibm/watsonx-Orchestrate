# AGENTS Guidelines for Coding Assistant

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
- Data structure and algorithm efficiency.
- Time and space complexity.
- Concurrency and thread-safety issues, if applicable.
- Resource management and error handling.
- Security concerns.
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

