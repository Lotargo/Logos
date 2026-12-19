;; Run from the repository root with SBCL and SWI-Prolog on PATH.
(require :asdf)
(make-package :cognitive-engine-noauto)
;; Use the optional-backend fallback used by the v10 Boolean worker.
(unless (find-package :ql)
  (defpackage :ql (:use :cl) (:export :quickload)))
(load "v7/engine/engine.lisp" :external-format :utf-8)
(in-package :cognitive-engine)

(let* ((proc (uiop:launch-program '("swipl" "-q" "-s" "v7/engine/daemon.pl")
                                  :input :stream :output :stream))
       (cell (list proc)))
  (unwind-protect
       (dolist (test '((:calculus (deriv (sin x) x) 0)
                       (:calculus (deriv (sin x) 1) 1000)
                       (:unified (add 1 2) 0)
                       (:unified (add 1 (carnot 0 300)) 1000)))
         (destructuring-bind (domain ast expected) test
           (let ((penalty (check-with-prolog ast domain cell :target)))
             (format t "CHECK ~a ~s => ~a~%" domain ast penalty)
             (assert (= expected penalty)))))
    (let ((active (car cell)))
      (write-line "quit" (uiop:process-info-input active))
      (force-output (uiop:process-info-input active))
      (uiop:wait-process active))))

;; Start from a rejected expression so each worker actually runs the search.
(dolist (test '((:calculus (deriv (sin x) 1)) (:unified (add 1 (carnot 0 300)))))
  (destructuring-bind (domain seed) test
    (let* ((*random-state* (sb-ext:seed-random-state 42))
           (*discovered-axioms* nil)
           (result (worker-loop seed domain 12 1 nil nil)))
      (format t "SEARCH ~a => ~s~%" domain result)
      (assert (null *discovered-axioms*))
      (assert (<= 1 (cdr result) 12)))))
(format t "Domain checks passed.~%")
