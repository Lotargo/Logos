;; Run from the repository root with SBCL and SWI-Prolog on PATH.
(require :asdf)
(make-package :cognitive-engine-noauto)
;; Use the optional-backend fallback used by the v10 Boolean worker.
(unless (find-package :ql)
  (defpackage :ql (:use :cl) (:export :quickload)))
(load "v7/engine/engine.lisp" :external-format :utf-8)
(in-package :cognitive-engine)

;; Running without Quicklisp must leave regression on the Prolog path.
(unless (fboundp 'ql:quickload)
  (%load-sonata-engine)
  (assert (not *sonata-engine-available*)))

(assert (simd-regression-eligible-p '(div (mul m1 m2) 2)))
(assert (not (simd-regression-eligible-p '(div m1 0.0))))
(assert (not (simd-regression-eligible-p '(mul m1 (div m2 (sub r r))))))
(assert (not (simd-regression-eligible-p '(add m1))))
(assert (not (simd-regression-eligible-p '(add m1 v3))))

(multiple-value-bind (*current-operators* *current-variables* *current-constants*)
    (get-domain-config :synthesis)
  (let ((*random-state* (sb-ext:seed-random-state 42)))
    (dotimes (i 50)
      (let ((circuit (bulk-swap-mutation 'seed)))
        (assert (consp circuit))
        (assert (<= (ast-size circuit) 19))))))

(let* ((proc (uiop:launch-program '("swipl" "-q" "-s" "v7/engine/daemon.pl")
                                  :input :stream :output :stream))
       (cell (list proc)))
  (unwind-protect
       (progn
         ;; An invalid division must reach Prolog even if native scoring is enabled.
         (let ((*sonata-engine-available* t))
           (assert (= 1000 (check-with-prolog '(div m1 (sub r r)) :regression cell)))
           (assert (< 0 (check-with-prolog '(div (mul m1 m2) (mul r r)) :regression cell) 1)))
         (dolist (test '((:multidim (wormhole v3_a v3_b) 1000)
                         (:multidim (teleport v3_a v3_b) 1000)
                         (:multidim (fold m3x3 m3x3) 1000)
                         (:multidim (cross v3_a v3_b) 0)
                         (:relativity (warp_drive 0.8 0.8) 1000)
                         (:relativity (tachyon 1.2) 1000)
                         (:relativity (add_vel 0.8 0.8) 0)
                         (:regression (div m1 0) 1000)
                         (:calculus (deriv (sin x) x) 0)
                         (:calculus (deriv (sin x) 1) 1000)
                         (:unified (add 1 2) 0)
                         (:unified (add 1 (carnot 0 300)) 1000)))
           (destructuring-bind (domain ast expected) test
             (let ((penalty (check-with-prolog ast domain cell (if (eq domain :unified) :structure :target))))
               (format t "CHECK ~a ~s => ~a~%" domain ast penalty)
               (assert (= expected penalty))))))
    (let ((active (car cell)))
      (write-line "quit" (uiop:process-info-input active))
      (force-output (uiop:process-info-input active))
      (uiop:wait-process active))))

;; Start from a rejected expression so each worker actually runs the search.
(dolist (test '((:multidim (add v3_a m3x3))
                (:relativity (gamma 1.2))
                (:calculus (deriv (sin x) 1))
                (:unified (add 1 (carnot 0 300)))))
  (destructuring-bind (domain seed) test
    (let* ((*random-state* (sb-ext:seed-random-state 42))
           (*discovered-axioms* nil)
           (result (worker-loop seed domain 12 1 nil nil)))
      (format t "SEARCH ~a => ~s~%" domain result)
      (assert (null *discovered-axioms*))
      (assert (<= 1 (cdr result) 12)))))
(format t "Domain checks passed.~%")
