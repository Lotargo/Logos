(require :asdf)
(make-package :cognitive-engine-noauto)

;; v7 references QL:QUICKLOAD in its optional Sonata loader. Make the symbol
;; readable so the existing fallback works in this CPU-only process.
(defpackage :ql (:use :cl) (:export :quickload))
(load "v7/engine/engine.lisp" :external-format :utf-8)
(in-package :cognitive-engine)

(defconstant +cell-max-depth+ 6)

(defun cell-truth-mask (ast prolog)
  (let ((input (uiop:process-info-input prolog))
        (output (uiop:process-info-output prolog)))
    (format input "~A.~%" (lisp-to-prolog ast))
    (force-output input)
    (let* ((raw-line (read-line output nil))
           (line (and raw-line (string-right-trim '(#\Return) raw-line)))
           (mask (and line (parse-integer line :junk-allowed t))))
      (unless (and mask (<= 0 mask 15) (string= line (write-to-string mask)))
        (error "Invalid Boolean evaluator response: ~S" line))
      mask)))

(defun cell-bounded-ast-p (ast remaining-depth)
  (and (plusp remaining-depth)
       (or (atom ast)
           (every (lambda (child) (cell-bounded-ast-p child (1- remaining-depth)))
                  (cdr ast)))))

(defun cell-synthesize (seed-ast goal limit seed prolog)
  (multiple-value-bind (operators variables constants) (get-domain-config :logic)
    ;; The historical mutator's arity table handles these binary operators.
    ;; Existing NOT nodes remain valid for evaluation and as seed subtrees.
    (let* ((*current-operators* (remove 'not operators))
           (*current-variables* variables)
           (*current-constants* constants)
           (*random-state* (sb-ext:seed-random-state seed))
           (best-ast seed-ast)
           (best-mask (cell-truth-mask seed-ast prolog))
           (best-distance (logcount (logxor best-mask goal)))
           (evaluations 1)
           (archive (make-array 16 :initial-element nil))
           (masks (list best-mask)))
      (setf (aref archive best-mask) best-ast)
      (loop repeat (1- limit)
            until (zerop best-distance)
            for parent = (aref archive (random-element masks))
            for candidate = (mutate parent)
            when (cell-bounded-ast-p candidate +cell-max-depth+)
              do (incf evaluations)
                 (let* ((mask (cell-truth-mask candidate prolog))
                        (known (aref archive mask))
                        (distance (logcount (logxor mask goal))))
                   (unless known (push mask masks))
                   (when (or (null known) (< (ast-size candidate) (ast-size known)))
                     (setf (aref archive mask) candidate))
                   (when (or (< distance best-distance)
                             (and (= distance best-distance)
                                  (< (ast-size candidate) (ast-size best-ast))))
                     (setf best-ast candidate
                           best-mask mask
                           best-distance distance))))
      (values best-ast best-mask evaluations))))

(defun cell-write-json-ast (ast stream)
  (etypecase ast
    (symbol
     (case ast
       (true (write-string "true" stream))
       (false (write-string "false" stream))
       (otherwise (format stream "\"~(~A~)\"" (symbol-name ast)))))
    (cons
     (write-char #\[ stream)
     (cell-write-json-ast (car ast) stream)
     (dolist (child (cdr ast))
       (write-char #\, stream)
       (cell-write-json-ast child stream))
     (write-char #\] stream))))

(defun cell-run (request swipl)
  (let ((prolog (uiop:launch-program
                 (list swipl "-q" "-f" "none" "-s" "v10/native/boolean.pl")
                 :input :stream :output :stream :error-output *error-output*)))
    (unwind-protect
         (sb-ext:with-timeout 6
           (destructuring-bind (operation ast &rest parameters) request
             (multiple-value-bind (candidate mask evaluations)
                 (ecase operation
                   (evaluate (values ast (cell-truth-mask ast prolog) 1))
                   (synthesize
                    (destructuring-bind (goal limit seed) parameters
                      (cell-synthesize ast goal limit seed prolog))))
               (format t "{\"truth_mask\":~D,\"evaluations\":~D,\"ast\":" mask evaluations)
               (cell-write-json-ast candidate *standard-output*)
               (format t "}~%"))))
      (close (uiop:process-info-input prolog) :abort t)
      (when (uiop:process-alive-p prolog)
        (uiop:terminate-process prolog :urgent t))
      (uiop:wait-process prolog)
      (close (uiop:process-info-output prolog)))))

(handler-case
    (let ((*read-eval* nil))
      (cell-run (read *standard-input*) (first (uiop:command-line-arguments))))
  (sb-ext:timeout () (sb-ext:exit :code 2))
  (error (condition)
    (format *error-output* "~A~%" condition)
    (sb-ext:exit :code 1)))
