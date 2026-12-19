(in-package :cognitive-engine)

(defvar *meta-evolution-enabled* t)
(defvar *discovered-axioms* nil)
(defvar *invented-op-counter* 0)

(defun extract-unique-variables (ast variables &optional acc)
  "Scans the AST and returns a list of unique variables found within it."
  (cond
    ((null ast) (remove-duplicates acc))
    ((atom ast)
     (if (member ast variables)
         (pushnew ast acc)
         acc))
    ((listp ast)
     (let ((acc-after-car (extract-unique-variables (car ast) variables acc)))
       (extract-unique-variables (cdr ast) variables acc-after-car)))))

(defun generate-random-ast-subtree (depth max-depth)
  "Generates a random AST subtree using current operators, variables, and constants."
  (if (or (>= depth max-depth) (< (random 100) 40))
      ;; Leaf node: return a random variable or constant
      (if (and (boundp '*current-variables*) (boundp '*current-constants*)
               *current-variables* *current-constants*)
          (if (< (random 100) 50)
              (random-element *current-variables*)
              (random-element *current-constants*))
          (if (and (boundp '*current-variables*) *current-variables*)
              (random-element *current-variables*)
              (if (and (boundp '*current-constants*) *current-constants*)
                  (random-element *current-constants*)
                  0)))
      ;; Internal node: select an operator
      (let ((op (if (and (boundp '*current-operators*) *current-operators*)
                    (random-element *current-operators*)
                    'add)))
        (if (member op '(deriv int))
            ;; deriv and int require 2 args: Expr and Var. The second arg must be a variable.
            (list op
                  (generate-random-ast-subtree (1+ depth) max-depth)
                  (if (and (boundp '*current-variables*) *current-variables*)
                      (random-element *current-variables*)
                      'x))
            (cons op (loop repeat (if (member op '(h x_gate y_gate z_gate transpose norm gamma delta_s not sin cos)) 1 2)
                           collect (generate-random-ast-subtree (1+ depth) max-depth)))))))

(defun inject-prolog-rule (proc-cell rule-str)
  "Sends an assertz command to the Prolog daemon to inject a new rule/fact."
  (let* ((proc (car proc-cell))
         (query (format nil "assertz((~A))." rule-str)))
    (handler-case
        (sb-ext:with-timeout 1.0
          (format (uiop:process-info-input proc) "~A~%" query)
          (force-output (uiop:process-info-input proc))
          (let ((response (read-line (uiop:process-info-output proc) nil :eof)))
            (and (stringp response) (string= (string-trim '(#\Space #\Return) response) "0.0"))))
      (sb-ext:timeout () nil)
      (error () nil))))

(defun retract-prolog-rule (proc-cell rule-str)
  "Sends a retract command to remove the injected rule."
  (let* ((proc (car proc-cell))
         (query (format nil "retract((~A))." rule-str)))
    (handler-case
        (sb-ext:with-timeout 1.0
          (format (uiop:process-info-input proc) "~A~%" query)
          (force-output (uiop:process-info-input proc))
          (let ((response (read-line (uiop:process-info-output proc) nil :eof)))
            (and (stringp response) (string= (string-trim '(#\Space #\Return) response) "0.0"))))
      (sb-ext:timeout () nil)
      (error () nil))))

(defun meta-mutate-axiom (proc-cell domain best-penalty check-fn)
  "Keep an alias only when its expansion improves the score and the alias reproduces it."
  (when (and *meta-evolution-enabled* (eq domain :unified))
    (let* ((body (generate-random-ast-subtree 0 3))
           (args (extract-unique-variables body *current-variables*)))
      (when (and args (consp body))
        (let ((score (funcall check-fn body domain proc-cell :target)))
          (when (< score best-penalty)
            (let* ((op (intern (format nil "INVENTED_OP_~D" (incf *invented-op-counter*))))
                   (candidate (cons op args))
                   (rule (format nil "unified_eval(~A, P) :- unified_eval(~A, P)"
                                 (lisp-to-prolog candidate) (lisp-to-prolog body))))
              (when (inject-prolog-rule proc-cell rule)
                (if (let ((*worker-expansions* (acons candidate body *worker-expansions*)))
                    (= score (funcall check-fn candidate domain proc-cell :target)))
                    (progn
                      (push (cons candidate body) *worker-expansions*)
                      (pushnew op *current-operators*)
                      (push rule *discovered-axioms*)
                      (values candidate score rule))
                    (progn
                      (retract-prolog-rule proc-cell rule)
                      (values nil nil nil)))))))))))
