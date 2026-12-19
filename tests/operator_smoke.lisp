;; Run from the repository root with SBCL, passing v8 or v9.
(require :asdf)
(defpackage :cognitive-engine (:use :cl))
(in-package :cognitive-engine)
(defvar *is-cli* t)
(defparameter *version* (first (uiop:command-line-arguments)))
(assert (member *version* '("v8" "v9") :test #'equal))
(load (format nil "~A/src/engine.lisp" *version*) :external-format :utf-8)
(in-package :cognitive-engine)

(let* ((proc (uiop:launch-program
              (list "swipl" "-q" "-s" (format nil "~A/prolog/daemon.pl" *version*))
              :input :stream :output :stream))
       (cell (list proc))
       (*current-operators* '(add))
       (*current-variables* '(x))
       (*current-constants* '(0))
       (*random-state* (sb-ext:seed-random-state 42))
       (*discovered-axioms* nil))
  (unwind-protect
       (progn
         (assert (= 1000 (check-with-prolog '(unregistered x) :unified cell)))
         (assert (= 0 (check-with-prolog '(add x 2) :unified cell)))
         (assert (null (meta-mutate-axiom cell :logic 1000 #'check-with-prolog)))
         (loop repeat 100 do
           (multiple-value-bind (candidate score rule)
               (meta-mutate-axiom cell :unified 1000 #'check-with-prolog)
             (when candidate
               (assert (equal rule (first *discovered-axioms*)))
               (assert (= score (check-with-prolog candidate :unified cell)))
               (assert (retract-prolog-rule cell rule))
               (assert (= 1000 (check-with-prolog candidate :unified cell)))
               (format t "~A checked ~A with penalty ~A~%" *version* rule score)
               (return)))
           finally (error "No valid alias was registered.")))
    (let ((active (car cell)))
      (write-line "quit" (uiop:process-info-input active))
      (force-output (uiop:process-info-input active))
      (uiop:wait-process active))))
